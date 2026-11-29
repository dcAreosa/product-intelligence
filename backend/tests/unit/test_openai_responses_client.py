from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from product_intelligence.api.dependencies import get_llm_client
from product_intelligence.application.ai_analyst_service import AiAnalystService
from product_intelligence.domain.ai_analyst import (
    AiAnalystQuestionRequest,
    AiChatMessage,
    AiRemoteExecutionPolicy,
    AiToolDefinition,
    LlmMalformedResponseError,
    LlmRateLimitError,
    LlmTimeoutError,
    LlmUnavailableError,
)
from product_intelligence.domain.auth import AnalyticalAuthorizationError, PrincipalContext
from product_intelligence.domain.intelligence import (
    IntelligenceContext,
    IntelligenceSourceOption,
)
from product_intelligence.infrastructure.config import Settings
from product_intelligence.infrastructure.llm import (
    LlamaCppHttpClient,
    OpenAiResponsesClientConfig,
    OpenAiResponsesHttpClient,
    validate_remote_openai_base_url,
)
from product_intelligence.main import create_app


def _sample_tools() -> tuple[AiToolDefinition, ...]:
    return (
        AiToolDefinition(
            name="search_unified_products",
            description="Search catalog products.",
            parameters_json_schema={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
        ),
    )


def test_remote_base_url_validation_and_secret_redaction() -> None:
    assert validate_remote_openai_base_url("https://api.openai.com/v1/") == (
        "https://api.openai.com/v1"
    )
    for bad in (
        "http://api.openai.com/v1",
        "https://user:pass@api.openai.com/v1",
        "https://api.openai.com/v1?foo=bar",
        "https://api.openai.com/v1#frag",
        "",
    ):
        with pytest.raises(ValueError, match="https://"):
            validate_remote_openai_base_url(bad)

    cfg = OpenAiResponsesClientConfig(
        api_key="sk-secret-unit-test-token",
        model_id="gpt-5-mini",
        max_context_tokens=128_000,
    )
    rendered = repr(cfg)
    assert "sk-secret-unit-test-token" not in rendered
    assert "***REDACTED***" in rendered
    assert cfg.store_responses is False

    client = OpenAiResponsesHttpClient(cfg)
    assert client.provider_name == "openai_responses_http"
    assert client.capabilities.provider_kind == "remote_api"
    assert client.capabilities.is_remote is True
    assert client.capabilities.supports_tool_calling is True
    assert client.capabilities.max_context_tokens == 128_000


async def test_openai_responses_multi_turn_serialization_and_usage_parsing() -> None:
    captured_requests: list[dict[str, object]] = []
    call_idx = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        assert request.url.path.endswith("/responses")
        assert request.headers["Authorization"] == "Bearer sk-mocked-remote-key"
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append(body)
        call_idx += 1
        if call_idx == 1:
            return httpx.Response(
                200,
                json={
                    "id": "resp_turn_1",
                    "model": "gpt-5-mini-2026-08-07",
                    "status": "completed",
                    "output": [
                        {
                            "id": "rs_opaque_1",
                            "type": "reasoning",
                            "encrypted_content": "opaque_blob_abc",
                        },
                        {
                            "id": "fc_1",
                            "type": "function_call",
                            "call_id": "call_abc_1",
                            "name": "search_unified_products",
                            "arguments": '{"query":"FUJI"}',
                        },
                    ],
                    "usage": {
                        "input_tokens": 500,
                        "input_tokens_details": {"cached_tokens": 120},
                        "output_tokens": 60,
                        "output_tokens_details": {"reasoning_tokens": 25},
                        "total_tokens": 560,
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "resp_turn_2",
                "model": "gpt-5-mini-2026-08-07",
                "status": "completed",
                "output": [
                    {
                        "id": "msg_2",
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "Found product FUJI00302."}],
                    }
                ],
                "usage": {
                    "input_tokens": 700,
                    "input_tokens_details": {"cached_tokens": 450},
                    "output_tokens": 90,
                    "output_tokens_details": {"reasoning_tokens": 30},
                    "total_tokens": 790,
                },
            },
        )

    client = OpenAiResponsesHttpClient(
        OpenAiResponsesClientConfig(
            api_key="sk-mocked-remote-key",
            model_id="gpt-5-mini",
            max_context_tokens=128_000,
        ),
        transport=httpx.MockTransport(_handler),
    )

    tools = _sample_tools()
    messages: list[AiChatMessage] = [
        AiChatMessage(role="system", content="Be analytical and read-only."),
        AiChatMessage(role="user", content="Find FUJI"),
    ]
    turn1 = await client.chat_completion(messages=messages, tools=tools, max_tokens=512)
    assert turn1.content is None
    assert turn1.finish_reason == "tool_calls"
    assert len(turn1.tool_calls) == 1
    assert turn1.tool_calls[0].call_id == "call_abc_1"
    assert turn1.tool_calls[0].arguments == {"query": "FUJI"}
    assert turn1.prompt_tokens == 500
    assert turn1.completion_tokens == 60
    assert turn1.cached_prompt_tokens == 120
    assert turn1.reasoning_tokens == 25
    assert turn1.provider_response_id == "resp_turn_1"
    assert "provider_reasoning_items" in turn1.metadata

    # Verify Responses API schema shape for turn 1.
    req1 = captured_requests[0]
    assert req1["instructions"] == "Be analytical and read-only."
    assert req1["store"] is False
    assert "temperature" not in req1  # gpt-5 defaults to omitting temperature
    assert req1["tools"] == [
        {
            "type": "function",
            "name": "search_unified_products",
            "description": "Search catalog products.",
            "parameters": dict(tools[0].parameters_json_schema),
            "strict": False,
        }
    ]
    assert req1["input"] == [
        {"role": "user", "content": [{"type": "input_text", "text": "Find FUJI"}]}
    ]

    # Continue with assistant tool_call + opaque reasoning item + tool result.
    messages.append(
        AiChatMessage(
            role="assistant",
            content=turn1.content or "",
            tool_calls=turn1.tool_calls,
            metadata=turn1.metadata,
        )
    )
    messages.append(
        AiChatMessage(
            role="tool",
            content='{"ok":true,"data":{"items":[{"sku":"FUJI00302"}]}}',
            tool_call_id="call_abc_1",
            name="search_unified_products",
        )
    )
    turn2 = await client.chat_completion(messages=messages, tools=(), max_tokens=512)
    assert turn2.content == "Found product FUJI00302."
    assert turn2.cached_prompt_tokens == 450
    assert turn2.reasoning_tokens == 30

    req2 = captured_requests[1]
    assert "tools" not in req2
    input2 = req2["input"]
    assert isinstance(input2, list)
    input_items = cast(list[dict[str, object]], input2)
    assert [item["type"] if "type" in item else item["role"] for item in input_items] == [
        "user",
        "reasoning",
        "function_call",
        "function_call_output",
    ]
    assert input_items[1]["encrypted_content"] == "opaque_blob_abc"
    assert input_items[2]["call_id"] == "call_abc_1"
    assert input_items[3]["call_id"] == "call_abc_1"


async def test_openai_responses_sends_temperature_for_gpt41_models() -> None:
    seen: list[dict[str, object]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "id": "resp_41",
                "model": "gpt-4.1-mini",
                "status": "completed",
                "output_text": "Done.",
                "output": [],
            },
        )

    client = OpenAiResponsesHttpClient(
        OpenAiResponsesClientConfig(
            api_key="sk-test-key",
            model_id="gpt-4.1-mini",
            max_context_tokens=128_000,
        ),
        transport=httpx.MockTransport(_handler),
    )
    resp = await client.chat_completion(
        messages=[AiChatMessage(role="user", content="Hi")],
        tools=(),
        max_tokens=128,
        temperature=0.0,
    )
    assert resp.content == "Done."
    assert seen[0]["temperature"] == 0.0


async def test_openai_responses_error_mappings_and_retry_bounds() -> None:
    # 1) 429 exhausts retries -> LlmRateLimitError (also LlmUnavailableError)
    attempts_429 = 0

    def _rate_limit(request: httpx.Request) -> httpx.Response:
        nonlocal attempts_429
        attempts_429 += 1
        return httpx.Response(
            429, headers={"Retry-After": "0"}, json={"error": {"message": "slow"}}
        )

    rl_client = OpenAiResponsesHttpClient(
        OpenAiResponsesClientConfig(
            api_key="sk-test-key",
            model_id="gpt-5-mini",
            max_retries=1,
        ),
        transport=httpx.MockTransport(_rate_limit),
    )
    with pytest.raises(LlmRateLimitError) as exc_info:
        await rl_client.chat_completion(
            messages=[AiChatMessage(role="user", content="Hi")], tools=(), max_tokens=64
        )
    assert isinstance(exc_info.value, LlmUnavailableError)
    assert attempts_429 == 2

    # 2) 401 fails immediately without retrying and never leaks key
    attempts_401 = 0

    def _unauth(request: httpx.Request) -> httpx.Response:
        nonlocal attempts_401
        attempts_401 += 1
        return httpx.Response(401, json={"error": {"message": "invalid"}})

    auth_client = OpenAiResponsesHttpClient(
        OpenAiResponsesClientConfig(
            api_key="sk-must-not-leak-in-error",
            model_id="gpt-5-mini",
            max_retries=2,
        ),
        transport=httpx.MockTransport(_unauth),
    )
    with pytest.raises(LlmUnavailableError) as unauth_err:
        await auth_client.chat_completion(
            messages=[AiChatMessage(role="user", content="Hi")], tools=(), max_tokens=64
        )
    assert attempts_401 == 1
    assert "sk-must-not-leak-in-error" not in str(unauth_err.value)

    # 3) 503 retries once then raises LlmUnavailableError
    attempts_503 = 0

    def _srv_err(request: httpx.Request) -> httpx.Response:
        nonlocal attempts_503
        attempts_503 += 1
        return httpx.Response(503, text="upstream down")

    srv_client = OpenAiResponsesHttpClient(
        OpenAiResponsesClientConfig(api_key="sk-test", model_id="gpt-5-mini", max_retries=1),
        transport=httpx.MockTransport(_srv_err),
    )
    with pytest.raises(LlmUnavailableError):
        await srv_client.chat_completion(
            messages=[AiChatMessage(role="user", content="Hi")], tools=(), max_tokens=64
        )
    assert attempts_503 == 2

    # 4) ReadTimeout -> LlmTimeoutError
    def _timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    to_client = OpenAiResponsesHttpClient(
        OpenAiResponsesClientConfig(api_key="sk-test", model_id="gpt-5-mini", max_retries=0),
        transport=httpx.MockTransport(_timeout),
    )
    with pytest.raises(LlmTimeoutError):
        await to_client.chat_completion(
            messages=[AiChatMessage(role="user", content="Hi")], tools=(), max_tokens=64
        )

    # 5) Invalid JSON or status=failed -> LlmMalformedResponseError
    bad_client = OpenAiResponsesHttpClient(
        OpenAiResponsesClientConfig(api_key="sk-test", model_id="gpt-5-mini", max_retries=0),
        transport=httpx.MockTransport(lambda req: httpx.Response(200, text="not-json")),
    )
    with pytest.raises(LlmMalformedResponseError):
        await bad_client.chat_completion(
            messages=[AiChatMessage(role="user", content="Hi")], tools=(), max_tokens=64
        )

    # 6) CancelledError propagates
    async def _cancel() -> None:
        cancel_client = OpenAiResponsesHttpClient(
            OpenAiResponsesClientConfig(api_key="sk-test", model_id="gpt-5-mini", max_retries=0),
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200, json={"status": "completed", "output": [], "output_text": "ok"}
                )
            ),
        )
        task = asyncio.create_task(
            cancel_client.chat_completion(
                messages=[AiChatMessage(role="user", content="Hi")], tools=(), max_tokens=64
            )
        )
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    await _cancel()


async def test_service_aggregates_cached_and_reasoning_tokens_across_turns() -> None:
    from product_intelligence.application.ai_evidence_normalizer import AiEvidenceNormalizer
    from product_intelligence.application.ai_tool_registry import AiToolRegistry

    intel_stub = SimpleNamespace(
        get_context=AsyncMock(
            return_value=IntelligenceContext(
                sources=(
                    IntelligenceSourceOption(
                        code="zoca_woocommerce",
                        name="Zoca",
                        source_type="woocommerce",
                        product_count=10,
                        last_import_at=None,
                    ),
                ),
                gsc_properties=(),
                ga4_properties=(),
                categories=(),
                ads_accounts=(),
                category_options=(),
            )
        )
    )

    turn = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal turn
        turn += 1
        if turn == 1:
            return httpx.Response(
                200,
                json={
                    "id": "r1",
                    "model": "gpt-5-mini",
                    "status": "completed",
                    "output": [
                        {"type": "reasoning", "encrypted_content": "e1"},
                        {
                            "type": "function_call",
                            "call_id": "c1",
                            "name": "get_intelligence_context",
                            "arguments": "{}",
                        },
                    ],
                    "usage": {
                        "input_tokens": 400,
                        "input_tokens_details": {"cached_tokens": 0},
                        "output_tokens": 50,
                        "output_tokens_details": {"reasoning_tokens": 20},
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "r2",
                "model": "gpt-5-mini",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "Context verified."}],
                    }
                ],
                "usage": {
                    "input_tokens": 600,
                    "input_tokens_details": {"cached_tokens": 350},
                    "output_tokens": 40,
                    "output_tokens_details": {"reasoning_tokens": 15},
                },
            },
        )

    llm = OpenAiResponsesHttpClient(
        OpenAiResponsesClientConfig(
            api_key="sk-test", model_id="gpt-5-mini", max_context_tokens=128_000
        ),
        transport=httpx.MockTransport(_handler),
    )
    registry = AiToolRegistry(
        intelligence_service=intel_stub,  # type: ignore[arg-type]
        gsc_service=SimpleNamespace(),  # type: ignore[arg-type]
        analytics_service=SimpleNamespace(),  # type: ignore[arg-type]
        ads_service=SimpleNamespace(),  # type: ignore[arg-type]
        normalizer=AiEvidenceNormalizer(),
    )
    svc_blocked_default = AiAnalystService(tool_registry=registry, llm_client=llm)
    with pytest.raises(AnalyticalAuthorizationError, match="disabled"):
        await svc_blocked_default.answer_question(
            principal=PrincipalContext.default_local_dev(),
            request=AiAnalystQuestionRequest(question="What stores exist?"),
        )
    assert turn == 0

    svc_blocked_real_data = AiAnalystService(
        tool_registry=registry,
        llm_client=llm,
        remote_policy=AiRemoteExecutionPolicy(
            data_origin="live_or_commercial_db",
            allow_remote=True,
            allow_real_data_remote=False,
        ),
    )
    with pytest.raises(AnalyticalAuthorizationError, match="AI_ANALYST_ALLOW_REAL_DATA_REMOTE"):
        await svc_blocked_real_data.answer_question(
            principal=PrincipalContext.default_local_dev(),
            request=AiAnalystQuestionRequest(question="What stores exist?"),
        )
    assert turn == 0

    svc = AiAnalystService(
        tool_registry=registry,
        llm_client=llm,
        remote_policy=AiRemoteExecutionPolicy(
            data_origin="synthetic_eval_fixtures",
            allow_remote=True,
        ),
    )

    res = await svc.answer_question(
        principal=PrincipalContext.default_local_dev(),
        request=AiAnalystQuestionRequest(question="What stores exist?"),
    )
    assert res.provider_name == "openai_responses_http"
    assert res.budget.provider_prompt_tokens == 1000
    assert res.budget.provider_completion_tokens == 90
    assert res.budget.provider_total_tokens == 1090
    assert res.budget.provider_cached_prompt_tokens == 350
    assert res.budget.provider_reasoning_tokens == 35


async def test_dependency_wiring_and_http_route_rejects_client_provider_override() -> None:
    dummy_req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    local_client = get_llm_client(request=dummy_req, settings=Settings())  # type: ignore[arg-type]
    assert isinstance(local_client, LlamaCppHttpClient)
    assert local_client.capabilities.is_remote is False

    # Fail-closed when remote_api is configured with real-data transmission disabled.
    with pytest.raises(AnalyticalAuthorizationError, match="AI_ANALYST_ALLOW_REAL_DATA_REMOTE"):
        get_llm_client(
            request=dummy_req,  # type: ignore[arg-type]
            settings=Settings(
                ai_analyst_provider="remote_api",
                ai_analyst_allow_remote=True,
                ai_analyst_allow_real_data_remote=False,
                ai_analyst_remote_api_key="sk-test",
                ai_analyst_remote_model_id="gpt-5-mini",
                ai_analyst_remote_max_context_tokens=128_000,
            ),
        )

    # Permitted only when both allow_remote and allow_real_data_remote are enabled.
    remote_client = get_llm_client(
        request=dummy_req,  # type: ignore[arg-type]
        settings=Settings(
            ai_analyst_provider="remote_api",
            ai_analyst_allow_remote=True,
            ai_analyst_allow_real_data_remote=True,
            ai_analyst_remote_api_key="sk-test",
            ai_analyst_remote_model_id="gpt-5-mini",
            ai_analyst_remote_max_context_tokens=128_000,
        ),
    )
    assert isinstance(remote_client, OpenAiResponsesHttpClient)
    assert remote_client.capabilities.is_remote is True

    app = create_app()
    app.state.db_manager = SimpleNamespace(session_factory=SimpleNamespace())
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for forbidden_body in (
            {"question": "Check FUJI", "provider": "remote_api"},
            {"question": "Check FUJI", "model_id": "gpt-5-mini"},
            {"question": "Check FUJI", "api_key": "sk-client-supplied"},
            {"question": "Check FUJI", "data_origin": "synthetic_eval_fixtures"},
            {"question": "Check FUJI", "allow_remote": True},
            {"question": "Check FUJI", "allow_real_data_remote": True},
        ):
            resp = await client.post(
                "/api/v1/intelligence/analyst/query",
                headers={
                    "X-AI-Provider": "remote_api",
                    "X-AI-Data-Origin": "synthetic_eval_fixtures",
                    "X-AI-Allow-Real-Data-Remote": "true",
                },
                json=forbidden_body,
            )
            assert resp.status_code == 422
            assert resp.json()["code"] == "validation_error"
