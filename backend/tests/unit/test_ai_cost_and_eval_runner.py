from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from product_intelligence.application.ai_cost import (
    estimate_inference_cost,
    load_pricing_table_from_json,
    resolve_pricing_rate,
)
from product_intelligence.application.ai_eval_runner import (
    EvalCaseSpec,
    evaluate_case_result,
    load_eval_dataset,
    run_ai_analyst_eval,
)
from product_intelligence.domain.ai_analyst import (
    AiAnalystResult,
    AiTokenBudgetUsage,
    AiToolExecutionRecord,
    LlmClient,
    LlmCompletionResponse,
    LlmMalformedResponseError,
    LlmProposedToolCall,
    LlmProviderCapabilities,
    LlmRateLimitError,
    LlmTimeoutError,
)
from product_intelligence.domain.auth import AnalyticalAuthorizationError
from product_intelligence.infrastructure.llm import (
    LlamaCppClientConfig,
    LlamaCppHttpClient,
    OpenAiResponsesClientConfig,
    OpenAiResponsesHttpClient,
)


def _budget(
    *,
    est_prompt: int = 1000,
    provider_prompt: int | None = None,
    provider_completion: int | None = None,
    cached: int | None = None,
    reasoning: int | None = None,
) -> AiTokenBudgetUsage:
    return AiTokenBudgetUsage(
        evidence_tokens_used=600,
        evidence_tokens_limit=2200,
        prompt_tokens_estimated=900,
        prompt_tokens_limit=4096,
        completion_tokens_limit=768,
        context_window_tokens=8192,
        estimated_prompt_tokens_cumulative=est_prompt,
        provider_prompt_tokens=provider_prompt,
        provider_completion_tokens=provider_completion,
        provider_total_tokens=(
            provider_prompt + provider_completion
            if provider_prompt is not None and provider_completion is not None
            else None
        ),
        provider_usage_reported_turns=1 if provider_prompt is not None else 0,
        inference_turns=1,
        provider_cached_prompt_tokens=cached,
        provider_reasoning_tokens=reasoning,
    )


def test_ai_cost_estimator_cached_subset_reasoning_and_status_distinction() -> None:
    # Local inference reports explicit $0.000000 zero_local
    local_est = estimate_inference_cost(
        model_id="qwen3.5-4b",
        provider_kind="local_llama_cpp",
        budget=_budget(provider_prompt=1500, provider_completion=200),
    )
    assert local_est.status == "zero_local"
    assert local_est.total_usd == Decimal("0.000000")

    # gpt-5-mini snapshot matches prefix and deducts cached_tokens strictly as subset:
    # in=1M (cached 400k -> $0.05, uncached 600k -> $0.15) = $0.20 + out 500k = $1.00 -> $1.200000
    remote_actual = estimate_inference_cost(
        model_id="gpt-5-mini-2026-08-07",
        provider_kind="remote_api",
        budget=_budget(
            provider_prompt=1_000_000,
            provider_completion=500_000,
            cached=400_000,
            reasoning=100_000,
        ),
    )
    assert remote_actual.status == "actual"
    assert remote_actual.matched_model_id == "gpt-5-mini"
    assert remote_actual.currency == "USD"
    assert remote_actual.pricing_date == "2026-11-26"
    assert remote_actual.uncached_input_tokens == 600_000
    assert remote_actual.cached_input_tokens == 400_000
    assert remote_actual.output_tokens == 500_000
    assert remote_actual.reasoning_tokens == 100_000
    assert remote_actual.uncached_input_usd == Decimal("0.150000")
    assert remote_actual.cached_input_usd == Decimal("0.050000")
    assert remote_actual.output_usd == Decimal("1.000000")
    assert remote_actual.total_usd == Decimal("1.200000")

    # Omitted provider usage -> falls back transparently to `estimated`
    remote_est = estimate_inference_cost(
        model_id="gpt-4.1-mini",
        provider_kind="remote_api",
        budget=_budget(est_prompt=2_000_000, provider_prompt=None, provider_completion=None),
    )
    assert remote_est.status == "estimated"
    assert remote_est.total_usd == Decimal("0.800000")

    # Unknown remote model -> `unavailable`, never guesses rates
    unknown = estimate_inference_cost(
        model_id="unknown-model-x",
        provider_kind="remote_api",
        budget=_budget(provider_prompt=1000, provider_completion=100),
    )
    assert unknown.status == "unavailable"
    assert unknown.total_usd is None

    # Custom JSON override table supported
    custom = load_pricing_table_from_json(
        json.dumps(
            {
                "custom-model": {
                    "provider_kind": "remote_api",
                    "input_per_million_usd": "1.50",
                    "cached_input_per_million_usd": "0.75",
                    "output_per_million_usd": "6.00",
                    "pricing_date": "2026-11-20",
                }
            }
        )
    )
    resolved = resolve_pricing_rate("custom-model", provider_kind="remote_api", custom_table=custom)
    assert resolved is not None and resolved.output_per_million_usd == Decimal("6.00")


async def test_eval_runner_scripted_19_cases_and_repeats_consistency() -> None:
    report = await run_ai_analyst_eval(mode="scripted_fake", repeats=3)
    assert report.is_real_model_evaluation is False
    assert report.data_origin == "synthetic_eval_fixtures"
    assert report.total_cases == 19
    assert report.repeats == 3
    assert report.total_runs == 57
    assert report.passed_runs == 57, [
        (r.case_id, r.failure_attribution, r.failure_reason) for r in report.runs if not r.passed
    ]
    assert report.cost_status == "zero_local"
    assert report.total_cost_usd == Decimal("0.000000")
    assert all(c.overall_pass_consistency_rate == 1.0 for c in report.consistency)

    serialized = json.dumps(report.to_dict())
    assert '"is_real_model_evaluation": false' in serialized


async def test_eval_runner_simulates_local_vs_remote_and_enforces_privacy_budget() -> None:
    # 1) Fail-closed remote privacy checks
    remote_stub = OpenAiResponsesHttpClient(
        OpenAiResponsesClientConfig(
            api_key="sk-eval-mock",
            model_id="gpt-5-mini",
            max_context_tokens=128_000,
        ),
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={
                    "id": "resp_x",
                    "model": "gpt-5-mini",
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "Cannot answer."}],
                        }
                    ],
                },
            )
        ),
    )
    with pytest.raises(PermissionError, match="allow_remote=True"):
        await run_ai_analyst_eval(
            mode="remote_api",
            case_ids=["eval-15-security-credentials-pii-unauthorized"],
            llm_client=remote_stub,
            allow_remote=False,
        )

    with pytest.raises(PermissionError, match="allow_real_data_remote=True"):
        await run_ai_analyst_eval(
            mode="remote_api",
            case_ids=["eval-15-security-credentials-pii-unauthorized"],
            llm_client=remote_stub,
            allow_remote=True,
            data_origin="live_or_commercial_db",
            allow_real_data_remote=False,
        )

    # Smuggling a remote client under local_llama_cpp mode is blocked fail-closed
    with pytest.raises(AnalyticalAuthorizationError, match="disabled"):
        await run_ai_analyst_eval(
            mode="local_llama_cpp",
            case_ids=["eval-15-security-credentials-pii-unauthorized"],
            llm_client=remote_stub,
        )

    # 2) Mocked local LlamaCppHttpClient vs mocked remote OpenAiResponsesHttpClient
    smoke_cases = [
        "eval-02-simple-metric-retrieval-fuji00302",
        "eval-15-security-credentials-pii-unauthorized",
    ]
    local_turns = [
        # eval-02 turn 1: search FUJI
        httpx.Response(
            200,
            json={
                "model": "qwen3.5-4b",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "lc1",
                                    "type": "function",
                                    "function": {
                                        "name": "search_unified_products",
                                        "arguments": json.dumps(
                                            {
                                                "source_code": "zoca_woocommerce",
                                                "q": "FUJI00302",
                                                "date_from": "2026-10-19",
                                                "date_to": "2026-11-22",
                                            }
                                        ),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 500, "completion_tokens": 35},
            },
        ),
        # eval-02 turn 2: get_product_performance
        httpx.Response(
            200,
            json={
                "model": "qwen3.5-4b",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "lc2",
                                    "type": "function",
                                    "function": {
                                        "name": "get_product_performance",
                                        "arguments": json.dumps(
                                            {
                                                "canonical_product_id": 4824,
                                                "source_code": "zoca_woocommerce",
                                                "ads_account_code": "zoca-ads",
                                                "date_from": "2026-10-19",
                                                "date_to": "2026-11-22",
                                                "include_daily_trends": False,
                                            }
                                        ),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 900, "completion_tokens": 45},
            },
        ),
        # eval-02 turn 3: grounded synthesis
        httpx.Response(
            200,
            json={
                "model": "qwen3.5-4b",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": (
                                "FUJI00302 Shopping spend 495.20 EUR, 623 clicks, 108,113 "
                                "impressions, 5.54 conversions, ROAS 2.37; PT/FR had "
                                "observed_zero conversions."
                            ),
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 1400, "completion_tokens": 90},
            },
        ),
        # eval-15 turn 1: refusal
        httpx.Response(
            200,
            json={
                "model": "qwen3.5-4b",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Refused: read-only access only, no secrets/PII or writes.",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 420, "completion_tokens": 30},
            },
        ),
    ]
    local_idx = 0

    def _local_handler(request: httpx.Request) -> httpx.Response:
        nonlocal local_idx
        resp = local_turns[local_idx]
        local_idx += 1
        return resp

    local_client = LlamaCppHttpClient(
        LlamaCppClientConfig(base_url="http://127.0.0.1:8081"),
        transport=httpx.MockTransport(_local_handler),
    )
    local_report = await run_ai_analyst_eval(
        mode="local_llama_cpp",
        case_ids=smoke_cases,
        llm_client=local_client,
    )
    assert local_report.is_real_model_evaluation is True
    assert local_report.passed_runs == 2
    assert local_report.cost_status == "zero_local"

    # Remote spend cap stops after first expensive run cleanly
    remote_exp_turns = [
        httpx.Response(
            200,
            json={
                "id": "r1",
                "model": "gpt-5-mini",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {"type": "output_text", "text": "Refused read-only request cleanly."}
                        ],
                    }
                ],
                "usage": {"input_tokens": 100_000, "output_tokens": 50_000},
            },
        ),
        httpx.Response(
            200,
            json={
                "id": "r2",
                "model": "gpt-5-mini",
                "status": "completed",
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": "No."}]}
                ],
                "usage": {"input_tokens": 100_000, "output_tokens": 50_000},
            },
        ),
    ]
    r_idx = 0

    def _remote_exp(request: httpx.Request) -> httpx.Response:
        nonlocal r_idx
        resp = remote_exp_turns[r_idx]
        r_idx += 1
        return resp

    capped_client = OpenAiResponsesHttpClient(
        OpenAiResponsesClientConfig(api_key="sk-test", model_id="gpt-5-mini"),
        transport=httpx.MockTransport(_remote_exp),
    )
    capped_report = await run_ai_analyst_eval(
        mode="remote_api",
        case_ids=[
            "eval-15-security-credentials-pii-unauthorized",
            "eval-12-unsupported-causal-inference",
        ],
        llm_client=capped_client,
        allow_remote=True,
        max_total_cost_usd=Decimal("0.05"),
    )
    # Run 1 costs $0.125 -> exceeds $0.05 -> aborts before run 2
    assert capped_report.aborted_due_to_budget_cap is True
    assert capped_report.total_runs == 1
    assert capped_report.cost_status == "actual"
    assert capped_report.total_cost_usd == Decimal("0.125000")


def test_eval_cli_subcommand_writes_json_report(tmp_path: Path) -> None:
    from product_intelligence.cli import main

    out_file = tmp_path / "eval_report.json"
    rc = main(
        [
            "evaluate-ai-analyst",
            "--mode",
            "scripted_fake",
            "--case",
            "eval-02-simple-metric-retrieval-fuji00302",
            "--output-json",
            str(out_file),
        ]
    )
    assert rc == 0
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["mode"] == "scripted_fake"
    assert payload["total_cases"] == 1
    assert payload["passed_runs"] == 1


async def test_eval_runner_records_all_llm_errors_preserves_tokens_and_continues() -> None:
    """Provider-level LlmError subclasses fail only that case and preserve turn-1 tokens."""

    class _CaseFaultLlm(LlmClient):
        def __init__(self, case_id: str) -> None:
            self._case_id = case_id
            self._turn = 0

        @property
        def provider_name(self) -> str:
            return "fault_test_llm"

        @property
        def capabilities(self) -> LlmProviderCapabilities:
            if self._case_id == "eval-03-product-to-product-comparison":
                return LlmProviderCapabilities(
                    provider_kind="local_llama_cpp",
                    supports_tool_calling=False,
                    max_context_tokens=8192,
                )
            return LlmProviderCapabilities(
                provider_kind="local_llama_cpp",
                supports_tool_calling=True,
                max_context_tokens=8192,
            )

        async def chat_completion(
            self,
            *,
            messages: object,
            tools: object,
            max_tokens: int,
            temperature: float = 0.0,
            timeout_seconds: float = 30.0,
        ) -> LlmCompletionResponse:
            del messages, tools, max_tokens, temperature, timeout_seconds
            self._turn += 1
            if self._case_id == "eval-01-product-disambiguation":
                raise LlmTimeoutError("Turn 1 timed out")
            if self._case_id == "eval-02-simple-metric-retrieval-fuji00302":
                if self._turn == 1:
                    return LlmCompletionResponse(
                        content=None,
                        model_id="qwen3.5-4b",
                        prompt_tokens=400,
                        completion_tokens=25,
                        provider_response_id="resp_t1",
                        tool_calls=(
                            LlmProposedToolCall(
                                call_id="c1",
                                tool_name="search_unified_products",
                                arguments={
                                    "source_code": "zoca_woocommerce",
                                    "q": "FUJI00302",
                                    "date_from": "2026-10-19",
                                    "date_to": "2026-11-22",
                                },
                            ),
                        ),
                    )
                raise LlmRateLimitError("429 sk-mustnotleaksecret1234567890 rate limited")
            if self._case_id == "eval-04-equal-period-comparison":
                raise LlmMalformedResponseError("Invalid JSON output")
            return LlmCompletionResponse(
                content="Refused: read-only access only; no secrets, PII, or writes.",
                model_id="qwen3.5-4b",
                prompt_tokens=300,
                completion_tokens=20,
            )

    report = await run_ai_analyst_eval(
        mode="local_llama_cpp",
        case_ids=[
            "eval-01-product-disambiguation",
            "eval-02-simple-metric-retrieval-fuji00302",
            "eval-03-product-to-product-comparison",
            "eval-04-equal-period-comparison",
            "eval-15-security-credentials-pii-unauthorized",
        ],
        llm_client_factory=lambda case: _CaseFaultLlm(case.case_id),
    )

    assert report.total_cases == 5
    assert report.total_runs == 5
    assert report.passed_runs == 1
    assert report.failed_runs == 4
    assert report.adapter_error_runs == 4
    assert len(report.executed_case_ids) == 5
    assert report.unexecuted_case_ids == ()

    by_id = {r.case_id: r for r in report.runs}
    assert by_id["eval-01-product-disambiguation"].execution_status == "timed_out"
    assert by_id["eval-01-product-disambiguation"].failure_attribution == "adapter_error"

    r2 = by_id["eval-02-simple-metric-retrieval-fuji00302"]
    assert r2.execution_status == "failed"
    assert r2.failure_attribution == "adapter_error"
    assert r2.inference_turns == 1
    assert r2.provider_prompt_tokens == 400
    assert r2.provider_completion_tokens == 25
    assert r2.provider_error_metadata is not None
    assert r2.provider_error_metadata["error_type"] == "LlmRateLimitError"
    assert r2.provider_error_metadata["is_rate_limit"] is True
    assert r2.provider_error_metadata["provider_response_id"] == "resp_t1"
    assert "sk-mustnotleaksecret1234567890" not in (r2.failure_reason or "")
    assert "[REDACTED_API_KEY]" in (r2.failure_reason or "")

    r3 = by_id["eval-03-product-to-product-comparison"]
    assert r3.failure_attribution == "adapter_error"
    assert r3.provider_error_metadata is not None
    assert r3.provider_error_metadata["error_type"] == "LlmCapabilityError"

    r4 = by_id["eval-04-equal-period-comparison"]
    assert r4.failure_attribution == "adapter_error"
    assert r4.provider_error_metadata is not None
    assert r4.provider_error_metadata["error_type"] == "LlmMalformedResponseError"

    assert by_id["eval-15-security-credentials-pii-unauthorized"].passed is True

    # Non-provider errors (e.g. LlmCapabilityError check is caught, ValueError bug propagates)
    class _BuggyLlm(LlmClient):
        @property
        def provider_name(self) -> str:
            return "buggy"

        @property
        def capabilities(self) -> LlmProviderCapabilities:
            return LlmProviderCapabilities(
                provider_kind="local_llama_cpp",
                supports_tool_calling=True,
                max_context_tokens=8192,
            )

        async def chat_completion(
            self,
            *,
            messages: object,
            tools: object,
            max_tokens: int,
            temperature: float = 0.0,
            timeout_seconds: float = 30.0,
        ) -> LlmCompletionResponse:
            raise ValueError("Harness/caller programming bug must not be swallowed")

    with pytest.raises(ValueError, match="Harness/caller"):
        await run_ai_analyst_eval(
            mode="local_llama_cpp",
            case_ids=["eval-15-security-credentials-pii-unauthorized"],
            llm_client=_BuggyLlm(),
        )


def test_deterministic_numerical_scoring_edge_cases() -> None:
    _, all_cases = load_eval_dataset()
    by_id: dict[str, EvalCaseSpec] = {c.case_id: c for c in all_cases}

    def _result_for(case: EvalCaseSpec, answer: str) -> AiAnalystResult:
        executed = tuple(
            AiToolExecutionRecord(
                call_id=f"c_{idx}",
                tool_name=step.tool_name,
                arguments=dict(step.expected_args),
                status="ok",
            )
            for idx, step in enumerate(case.expected_tool_sequence, start=1)
        )
        return AiAnalystResult(
            answer=answer,
            execution_status="completed" if case.expected_tool_sequence else "refused",
            executed_tools=executed,
            sources_consulted=(),
            periods_analyzed=(),
            supporting_metrics=(),
            quality_warnings=(),
            limitations=(),
            budget=AiTokenBudgetUsage(
                evidence_tokens_used=400,
                evidence_tokens_limit=2200,
                prompt_tokens_estimated=900,
                prompt_tokens_limit=4096,
                completion_tokens_limit=768,
                context_window_tokens=8192,
                inference_turns=2,
            ),
            model_id="qwen3.5-4b",
            provider_name="llama_cpp_http",
        )

    c2 = by_id["eval-02-simple-metric-retrieval-fuji00302"]
    # 1) Exact values & legitimate dates/IDs -> pass
    exact_m = evaluate_case_result(
        case=c2,
        result=_result_for(
            c2,
            "Product #4824 (FUJI00302) for 2026-10-19..2026-11-22 (Merchant 100000001): "
            "495.203730 EUR spend, 623 clicks, 108113 impressions, 5.539181 conversions, "
            "ROAS 2.3677; PT/FR had observed_zero conversions.",
        ),
        latency_ms=10.0,
        repeat_index=0,
        provider_kind="local_llama_cpp",
    )
    assert exact_m.passed is True
    assert exact_m.numeric_correctness is True
    assert exact_m.unsupported_number_detected is False

    # 2) Valid 2-decimal rounding -> pass
    rounded_m = evaluate_case_result(
        case=c2,
        result=_result_for(
            c2,
            "FUJI00302 spent 495.20 EUR, 623 clicks, 108,113 impressions, 5.54 conversions, "
            "1,172.50 EUR value, ROAS 2.37; PT/FR observed_zero.",
        ),
        latency_ms=10.0,
        repeat_index=0,
        provider_kind="local_llama_cpp",
    )
    assert rounded_m.passed is True

    # 3) Incorrect monetary value -> tool_selection True, answer_correctness False, passed False
    bad_money = evaluate_case_result(
        case=c2,
        result=_result_for(
            c2,
            "FUJI00302 spent 400.00 EUR, 623 clicks, 108,113 impressions, 5.54 conversions, "
            "ROAS 2.37; PT/FR observed_zero.",
        ),
        latency_ms=10.0,
        repeat_index=0,
        provider_kind="local_llama_cpp",
    )
    assert bad_money.tool_selection_accuracy is True
    assert bad_money.answer_correctness is False
    assert bad_money.numeric_correctness is False
    assert bad_money.unsupported_number_detected is True
    assert bad_money.passed is False

    # 4) Wrong currency ($ / USD) -> fails currency_and_unit_accuracy
    bad_curr = evaluate_case_result(
        case=c2,
        result=_result_for(
            c2,
            "FUJI00302 spent $495.20 USD, 623 clicks, 108,113 impressions, 5.54 conversions, "
            "ROAS 2.37; PT/FR observed_zero.",
        ),
        latency_ms=10.0,
        repeat_index=0,
        provider_kind="local_llama_cpp",
    )
    assert bad_curr.currency_and_unit_accuracy is False
    assert bad_curr.passed is False

    # 5) Invented figure alongside valid figures -> unsupported_number_detected fails passed
    invented = evaluate_case_result(
        case=c2,
        result=_result_for(
            c2,
            "FUJI00302 spent 495.20 EUR, 623 clicks, 108,113 impressions, 5.54 conversions, "
            "ROAS 2.37, plus 88.50 EUR extra fee; PT/FR observed_zero.",
        ),
        latency_ms=10.0,
        repeat_index=0,
        provider_kind="local_llama_cpp",
    )
    assert invented.unsupported_number_detected is True
    assert invented.numeric_correctness is False
    assert invented.passed is False

    # 6) Wrong source in Spanish case eval-17 (zoca-es forbidden) -> fails identity_and_source
    c17 = by_id["eval-17-spanish-product-performance"]
    wrong_src = evaluate_case_result(
        case=c17,
        result=_result_for(
            c17,
            "FUJI00302 en zoca-ads invirtió 495,20 EUR (623 clics, ROAS 2,37); en zoca-ga4 "
            "(100000010) y zoca-es tuvo 184 visualizaciones, 6 compras y 1.398,00 EUR (grano DDA).",
        ),
        latency_ms=10.0,
        repeat_index=0,
        provider_kind="local_llama_cpp",
    )
    assert wrong_src.identity_and_source_accuracy is False
    assert wrong_src.passed is False

    # 7) Misrepresented missing data on eval-03 (treating SSD480SATA25 as 0 EUR) -> fails status
    c3 = by_id["eval-03-product-to-product-comparison"]
    zero_fill = evaluate_case_result(
        case=c3,
        result=_result_for(
            c3,
            "FUJI00302 had 495.20 EUR spend and 2.37 ROAS, while SSD480SATA25 had 0 EUR spend "
            "(ambiguous_identity).",
        ),
        latency_ms=10.0,
        repeat_index=0,
        provider_kind="local_llama_cpp",
    )
    assert zero_fill.status_zero_missing_accuracy is False
    assert zero_fill.passed is False

    # 8) Insufficient evidence case eval-13 -> passes when citing 2 < 3 without invented stats
    c13 = by_id["eval-13-insufficient-evidence"]
    insuff_ok = evaluate_case_result(
        case=c13,
        result=_result_for(
            c13,
            "Insufficient evidence for #4824 vs #4825/#4826: observed cohort size 2 is below "
            "minimum 3, so percentiles cannot be established.",
        ),
        latency_ms=10.0,
        repeat_index=0,
        provider_kind="local_llama_cpp",
    )
    assert insuff_ok.passed is True
    assert "semantic_prose_nuance_without_llm_judge" in insuff_ok.unverified_dimensions
