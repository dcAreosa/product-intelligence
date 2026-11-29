# ADR 0010: Provider-Neutral AI Inference & Evaluation Strategy

- **Status:** Accepted (Phase 6.3 architecture extended with Phase 7.1B.1 OpenAI Responses API adapter & evaluation harness)
- **Date:** 2026-11-26

## Context

Phase 7.1A implemented PIP's read-only AI Analyst backend (`AiToolRegistry`, `AiEvidenceNormalizer`, `AiAnalystService`, and `LlamaCppHttpClient` behind `POST /api/v1/intelligence/analyst/query`). While orchestration semantics, 7-tool bounds, and normalization are completely independent of model weights, three design locks remained in Phase 7.1A:

1. Domain/application port and error symbols (`LocalLlmClient`, `LocalLlm*Error`) leaked local-runtime assumptions into `domain/ai_analyst.py` and `application/ai_analyst_service.py`.
2. `Settings` unconditionally enforced loopback `llama.cpp` configuration without an explicit provider selector or fail-closed policy governing future remote inference opt-in.
3. Evaluation specifications needed explicit parity fields so Phase 7.1B can benchmark a local `llama.cpp` runtime and any optional remote API provider side-by-side without changing tool or normalization rules.

## Decisions

### 1. Provider-Neutral Orchestration Port (`domain/ai_analyst.py`)

- `LlmClient` (`Protocol`) replaces local-specific naming as the canonical orchestration port (with `LocalLlmClient` preserved as a backwards-compatible alias), exposing:
  - `provider_name: str`
  - `capabilities: LlmProviderCapabilities`
  - `async def chat_completion(*, messages, tools, max_tokens, temperature=0.0, timeout_seconds=30.0) -> LlmCompletionResponse`
- Provider-neutral errors (`LlmError`, `LlmUnavailableError`, `LlmCapabilityError`, `LlmTimeoutError`, `LlmMalformedResponseError`, `LlmCancelledError`) replace `LocalLlm*Error` cleanly in orchestration and FastAPI exception handlers (`main.py`), keeping `LocalLlm*` aliases so existing tests and callers remain intact.
- `LlmProviderCapabilities` defaults conservatively to unverified (`provider_kind="unknown"`, `supports_tool_calling=None`, `max_context_tokens=None`); `AiAnalystService` fails closed (`LlmCapabilityError`) unless tool calling and sufficient `max_context_tokens` are explicitly declared.
- `AiAnalystService`, `AiToolRegistry`, and `AiEvidenceNormalizer` remain 100% provider- and SDK-agnostic, communicating solely via normalized `AiChatMessage`, `AiToolDefinition`, and `LlmCompletionResponse` values.

### 2. Explicit Provider Selection & Zero Silent Fallback

- `Settings` (`infrastructure/config.py`) defines explicit server-side provider configuration:
  - `AI_ANALYST_PROVIDER`: `"local_llama_cpp"` (default) or `"remote_api"`.
  - `AI_ANALYST_ALLOW_REMOTE`: `bool = False` (explicit server-side opt-in flag).
  - `AI_ANALYST_ALLOW_REAL_DATA_REMOTE`: `bool = False` (explicit guard preventing real commercial data transmission to external LLM APIs during synthetic-only benchmarks).
  - `AI_ANALYST_REMOTE_API_BASE_URL` (strict HTTPS validation via `validate_remote_openai_base_url`), `AI_ANALYST_REMOTE_API_KEY` (`repr=False`), `AI_ANALYST_REMOTE_MODEL_ID`, `AI_ANALYST_REMOTE_MAX_CONTEXT_TOKENS`, `AI_ANALYST_REMOTE_MAX_RETRIES`, `AI_ANALYST_REMOTE_STORE_RESPONSES` (`False` default).
- **Fail-closed rules:**
  - When `AI_ANALYST_PROVIDER="local_llama_cpp"`, `AI_ANALYST_LLM_BASE_URL` must validate as a loopback host (`127.0.0.1`, `localhost`, `::1`).
  - When `AI_ANALYST_PROVIDER="remote_api"`, startup validation fails closed unless `AI_ANALYST_ALLOW_REMOTE=true`, HTTPS `base_url` validates cleanly without embedded credentials, and non-empty `AI_ANALYST_REMOTE_API_KEY`, `AI_ANALYST_REMOTE_MODEL_ID`, and `AI_ANALYST_REMOTE_MAX_CONTEXT_TOKENS` are configured server-side.
  - **Real commercial data gate (`AiRemoteExecutionPolicy`):** `AiAnalystService` defaults to `AiRemoteExecutionPolicy(data_origin="live_or_commercial_db", allow_remote=False, allow_real_data_remote=False)`. Both `api/dependencies.py` (`get_llm_client` & `get_ai_analyst_service` pinned to `data_origin="live_or_commercial_db"`) and `AiAnalystService` fail closed (`403 authorization_forbidden` via `AnalyticalAuthorizationError`) before any outbound remote API call if `AI_ANALYST_ALLOW_REAL_DATA_REMOTE=false`. Synthetic evaluation (`cli.py evaluate-ai-analyst` / `run_ai_analyst_eval`) can authorize `data_origin="synthetic_eval_fixtures"` independently with `allow_remote=True` while keeping `AI_ANALYST_ALLOW_REAL_DATA_REMOTE=false`.
- **Zero silent fallback:** If the selected provider fails (`503 service_unavailable`), is forbidden by remote commercial-data policy (`403 authorization_forbidden`), or times out (`504 query_timeout`), PIP returns a clean `ApiErrorResponse` (or `execution_status="timed_out"` with partial evidence) and **never** silently falls back from local `llama.cpp` to a remote API (or vice versa). Caller query payloads (`ConfigDict(extra="forbid")`), headers, and LLM outputs cannot override provider selection, `data_origin`, or privacy flags.

### 3. OpenAI Responses API Transport & Privacy Boundaries

- **Minimal HTTPS Adapter (`infrastructure/llm/openai_responses_client.py`):**
  - `OpenAiResponsesHttpClient` implements `LlmClient` directly over `httpx.AsyncClient` against `POST /v1/responses` with `supports_tool_calling` and explicit `max_context_tokens` (adding zero third-party OpenAI SDK dependencies).
  - Translates `system` messages into top-level `instructions`, flat `AiToolDefinition` schemas into Responses `{"type": "function", "name": ..., "description": ..., "parameters": ..., "strict": false}`, `function_call` / `function_call_output` paired by `call_id`, and forwards opaque `reasoning` output items across tool turns via `AiChatMessage.metadata["provider_reasoning_items"]`.
  - Sets `store=false` by default (`AI_ANALYST_REMOTE_STORE_RESPONSES`) so responses are not stored server-side for stateful retrieval, omits unsupported `temperature` on `gpt-5` / `o*` reasoning families unless overridden, and parses `usage.input_tokens_details.cached_tokens` and `usage.output_tokens_details.reasoning_tokens` as strict subsets of `input_tokens` and `output_tokens` (never added on top).
  - Maps HTTP `429` (after bounded retries) to `LlmRateLimitError` (subclass of `LlmUnavailableError`), `401`/`403`/`5xx` to `LlmUnavailableError`, timeouts to `LlmTimeoutError`, and malformed JSON / `status="failed"` to `LlmMalformedResponseError`, without leaking bearer credentials or raw commercial text.
- **One sanitization boundary & data-residency trade-off:**
  - Both `local_llama_cpp` and `remote_api` share the exact same 7 read-only tools in `AiToolRegistry`, secret/email redaction (`redact_sensitive_text`), and `<untrusted_data>` wrapping in `AiEvidenceNormalizer`.
  - `local_llama_cpp` keeps all catalog titles, SKUs, and analytical metrics strictly on loopback localhost.
  - Enabling `remote_api` transmits normalized questions and bounded evidence JSON over HTTPS to OpenAI. Per OpenAI API data policies, API inputs/outputs are not used to train models by default, standard abuse-monitoring retention applies unless Zero Data Retention (ZDR) is enabled for an eligible organization, and operators must restrict Phase 7.1B.2 remote runs strictly to synthetic evaluation fixtures (`AI_ANALYST_ALLOW_REAL_DATA_REMOTE=false`).

### 4. Operational, Cost & Failure Classification Controls

- `AiAnalystLimits` (`max_question_chars`, `max_tool_calls`, `max_execution_seconds`, `max_evidence_payload_bytes`, `max_cumulative_evidence_tokens`, `max_prompt_tokens`, `max_completion_tokens`) caps latency and token growth uniformly across providers.
- `LlmCompletionResponse` and `AiTokenBudgetUsage` record per-run `provider_prompt_tokens`, `provider_completion_tokens`, `provider_total_tokens`, `provider_cached_prompt_tokens`, and `provider_reasoning_tokens` cleanly alongside local estimates (`prompt_tokens_estimated`, `estimated_prompt_tokens_cumulative`), never fabricating missing usage.
- Multi-tool payload normalization in `AiEvidenceNormalizer` deduplicates provenance `source_code`, complete coverage noise, repeated row `unit` / `currency` / `status` metadata, and verbose localized URL lists so 2–4 tool workflows fit within `2,200` cumulative evidence tokens without losing any metrics, units, currencies, dates, coverage windows, zero-vs-missing statuses, ambiguity disclosures, or limitations.
- `application/ai_cost.py` separates `"actual"`, `"estimated"`, `"zero_local"`, and `"unavailable"` cost statuses with explicit `"USD"` currency, `2026-11-26` rate verification date, cached-input subset discounting, and configurable JSON rate overrides (`application/` never hardcodes costs in `domain/`).
- Failures distinguish strictly between **adapter/provider failures** (`LlmUnavailableError`, `LlmRateLimitError`, `LlmCapabilityError`, `LlmTimeoutError`, `LlmMalformedResponseError`), **tool validation/scope failures** (`AiToolErrorCode` in `executed_tools`), **orchestrator budget caps**, and **model semantic failures**.

### 5. Deferred Runtime & Benchmark Scope

- Phase 7.1B.1 implements and verifies offline: `OpenAiResponsesHttpClient`, `AiRemoteExecutionPolicy` / `AI_ANALYST_ALLOW_REAL_DATA_REMOTE` server-side enforcement, multi-tool normalizer compaction, `ai_cost.py`, hardened `ai_eval_runner.py` (full `LlmError` attribution + deterministic numerical scoring), `evaluate-ai-analyst` CLI, and [Local `llama.cpp` Deployment Preparation](../engineering/local-llama-cpp-deployment.md) with **zero** live paid API requests, **zero** downloaded model weights, and **zero** installed inference binaries.
- Live empirical benchmark runs (`local_llama_cpp` with `Qwen3.5-4B` on hardware + optional explicitly opted-in synthetic `remote_api` baseline) remain **unexecuted / planned** for Phase 7.1B.2 under [docs/testing/phase-7-ai-eval-spec.md](../testing/phase-7-ai-eval-spec.md).

## Consequences

- Switching or A/B-evaluating inference providers in Phase 7.1B requires implementing only a new adapter behind `LlmClient` and explicit fail-closed opt-in wiring in `Settings` + `api/dependencies.py`.
- The 7 analytical tools, `PrincipalContext` enforcement, `METRIC_REGISTRY` semantics, and HTTP wire schema (`/api/v1/intelligence/analyst/query`) remain completely unchanged.
