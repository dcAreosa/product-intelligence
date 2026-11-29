# ADR 0006: Local AI Analyst Architecture, Tool Semantics, and Inference Feasibility

- **Status:** Accepted (Phase 7.0 Architecture & Feasibility Baseline; Amended in Phase 6.2A)
- **Date:** 2026-11-25
- **Baseline Commit:** `d90f465` (with Phase 7.0 GSC/GA4 detail missing-vs-zero semantics fix)

## Context

PIP integrates verified commercial data (`zoca_woocommerce`, October 22 catalog snapshot), WPML URL identities, GSC organic search metrics (`zoca-gsc`), GA4 item analytics (`zoca-ga4` preferred `100000010` vs legacy `zoca-es` `100000020`), and Google Ads v26 performance (`zoca-ads` `1234567890`, Merchant `100000001`). The standalone Opportunity Engine has been deliberately postponed, and business opportunity thresholds must never be hardcoded or invented by an LLM.

We need an architecture for a **local-only AI analyst** that answers natural-language analytical questions using PIP's deterministic application services, without cloud LLM dependencies, SQL generation, autonomous agent swarms, or generic RAG pipelines.

## Decisions

### 1. Bounded Tool-Calling Architecture Over `application/` Services (No SQL / HTTP / Shell)

- The AI analyst interacts with PIP **exclusively** through an explicit typed **Tool Registry** (`application/ai_tool_registry.py`) that validates arguments with Pydantic v2 / domain validators and invokes existing read-only application services (`UnifiedIntelligenceService`, `AdsQueryService`, `GscQueryService`, `AnalyticsQueryService`) in-process using injected repositories.
- The model **never** receives raw SQL access, shell access, filesystem paths, HTTP client access, WooCommerce keys, Google OAuth/service-account credentials, or database connection strings.
- **No arbitrary business scoring:** The AI analyst may summarize, compare, and contextualize retrieved metrics using `METRIC_REGISTRY` rules and cohort distributions, but must never compute financial metrics outside PIP services or assign hardcoded "opportunity scores".

### 2. Normalized AI-Facing Metric Semantics (8 Canonical States -> Amended to 7 + Independent Coverage)

> **Amended in Phase 6.2A (below):** `outside_coverage` was separated into independent `AiCoverageStatus`, leaving **7** canonical `AiMetricStatus` states.

To prevent an LLM from conflating missing, withheld, uncovered, or incompatible slices with genuine observed zeros, every AI-facing evidence metric uses a normalized `AiMetricValue(value, unit, status, note)` contract with 8 exhaustive `AiMetricStatus` states:

1. `observed` — Numeric/enum value backed by `matched_available` (non-zero or commercial point-in-time value present).
2. `observed_zero` — Genuine `0` / `0.00` recorded inside a `matched_available` slice with valid instrumentation (`purchase_tracking_observed=True` for GA4 purchase/revenue; e.g., `FUJI00302` Ads PT/FR `0.000000` conversions on active spend/clicks).
3. `not_observed` — `no_observations_in_window`, unpriced/unmanaged WooCommerce attribute, or undefined ratio (`clicks/impr` when `impr == 0` under no observations). Value is strictly `null`.
4. `outside_coverage` — Requested range exceeds source `covered_from..covered_to` in `WindowCoverageReport` (e.g., GSC uncovers `2026-11-16..2026-11-22`; Ads uncovers `2026-09-14..2026-10-18`). Value for uncovered periods is `null`; partial-window totals require explicit overlap disclosure.
5. `ambiguous_identity` — Duplicate SKU or colliding URL (`observations_unmatched` with `ambiguous_skus`, e.g., `SSD480SATA25` across `#976`/`#977`). Attribution is withheld and value is `null`.
6. `withheld` — Instrumentation exists at property/account level, but boundary policy blocks disclosure (legacy `zoca-es` GA4 missing purchase instrumentation `purchase_tracking_observed=False`; currency mismatch blocking monetary/ROAS fields). Value is `null`.
7. `incompatible` — Cross-store/property/account violation (`zoca-ads` requested with `digalco_woocommerce`), legacy-vs-active property conflict, `comparable=False` delta, or invalid cross-grain division (`ga4_items_purchased / gsc_clicks`).
8. `insufficient_evidence` — Sample below `MIN_BENCHMARK_OBSERVED_SIZE` (`3`), `not_configured`, empty cohort denominator, or truncation/sampling disclosure (`insufficient_evidence=True`).

*Minimal Phase 7.0 backend correction applied:* `_detail_gsc_for_product`, `_detail_ga4_for_product`, `ProductGscOrGa4Empty`, and comparison `ProductGa4DailyPoint` previously returned `0` / `Decimal("0.00")` when `availability.state != "matched_available"` or monetary/purchase fields were withheld; those fields are now `None` (`null` in JSON), matching `list_products`, comparisons, and `_detail_ads_for_product`.

### 3. Local Inference Feasibility & Runtime Choice

Inspected host/WSL2 hardware (`2026-11-25`):
- **CPU:** Intel Core Ultra 7 155U (Meteor Lake, 7 cores / 14 threads, `avx2`, `avx_vnni`, `f16c`).
- **Memory:** `15 GiB` allocated to WSL2 (`13 GiB` available, `4 GiB` swap) out of `33.77 GB` (~32 GiB) physical Windows host RAM.
- **GPU / WSL2 Device:** Intel integrated Graphics (`AdapterRAM` reported `2.0 GiB`, driver `32.0.101.6874`, unified system memory); **no discrete NVIDIA CUDA GPU**. `/dev/dxg` exists in WSL2 while `/dev/dri` is absent, meaning CUDA is unavailable and Linux-native DRM/Vulkan inside WSL2 is unexposed without WDDM bridge setup.
- **Disk:** `1007 GiB` total, `865 GiB` available (`10%` used). No runtimes or GGUF models preinstalled.

Decisions:
- **Primary Runtime:** **`llama.cpp` (`llama-server`)** bound to `127.0.0.1:8081` (preferably Windows-host `llama-server` with `--device Vulkan0` utilizing host Intel Graphics + 32 GB RAM pool, or WSL2-native CPU `AVX-VNNI` `llama-server` pinned to 7 threads and `--ctx-size 8192`). Chosen for native JSON-Schema / GBNF grammar-constrained tool calling (`tools`), zero telemetry, small binary overhead, and pinned GGUF SHA-256 reproducibility.
- **Alternative Runtime:** **Ollama** (bound to `127.0.0.1:11434` via OpenAI-compatible `/v1/chat/completions` + JSON schema format) where model lifecycle ergonomics are prioritized.
- **Model Class Criteria:** `4B–8B` `Q4_K_M` GGUF (`<= 6.5 GiB` RSS incl. 8k KV cache so WSL2 does not swap-thrash), native function/tool-calling alignment, deterministic `temperature=0.0`, ES/EN bilingual accuracy for WooCommerce SKUs/titles, verified empirically against the Phase 7.0 evaluation fixture rather than selected by parameter count or chatbot benchmarks.

### 4. Bounded Orchestration Loop (Single Analyst, No Autonomous Swarm)

> **Amended in Phase 6.2A & ADR 0010:** Evidence payloads are capped at `<= 8 KiB` (`8,192` bytes, `<= 2,200` cumulative evidence tokens per turn) and orchestration speaks to the provider-neutral `LlmClient` port.

```
User Question + UI Context
  │
  ▼
AiAnalystService (application/ai_analyst_service.py)
  ├─ Input validation & max question length
  ├─ Turn 1..N (max_tool_calls = 4, timeout_s = 90)
  │    ├─ Prompt = Trusted System Rules + Untrusted Delimited User/Catalog Data + Tool Schemas
  │    ├─ LocalLlmClient.chat_completion() [JSON schema / tool call only]
  │    ├─ AiToolRegistry.validate_and_execute()
  │    │    ├─ Scope & boundary checks (source/property/account compatibility, date bounds <= 180d, page_size <= 25)
  │    │    └─ Deterministic PIP query service -> EvidenceNormalizer -> Bounded EvidencePayload (<= 32 KiB)
  └─ Final Grounded Response:
       answer + citations (source, window, metric_ids, availability_states) + limitations + executed_tools
```

### 5. Security & Future Auth Readiness (Superseded by `ADR 0009`)

> **Implemented in `ADR 0009`:** `PrincipalContext` and fail-closed `AUTH_MODE=token` authentication now protect every analytical HTTP route (including `/api/v1/intelligence/analyst/query`).

- Currently, PIP FastAPI routes expose no authentication/RBAC middleware and rely on `127.0.0.1` dev binding plus Vite `/api` proxying. **Localhost binding is insufficient for any multi-user or LAN deployment.**
- Phase 7.1 introduces a `PrincipalContext` / authorization hook at the tool-execution boundary (`allowed_source_codes`, read-only role enforcement) even when defaulted to local single-operator dev mode.
- **Untrusted catalog/analytics text defense:** WooCommerce titles, categories, campaign names, and URLs are wrapped in explicit data delimiters (`<untrusted_data>`) with control-character stripping and length truncation; system instructions enforce strict data-vs-instruction separation so malicious product titles cannot trigger extra tool calls or bypass refusals.
- **No PII:** Tool schemas explicitly omit customer email, shipping/billing addresses, order IDs, user IDs, and secret settings.

## Consequences

- Phase 7.1 requires **zero new database migrations or tables** for stateless single-turn / ephemeral session Q&A.
- Determinism and numerical correctness stay 100% inside tested PIP query repositories; the local LLM never touches raw facts, credentials, or arithmetic.
- Benchmark thresholds (`>= 95%` tool correctness, `100%` numerical accuracy & unauthorized-refusal compliance, `0%` zero-fill confusion on missing/withheld states) gate UI rollout.

## Amendment (Phase 6.2A — Contract & Prompt/Evidence Budget Hardening)

Independent architecture and evaluation review prior to Phase 7.1 implementation identified four contract refinements needed before building `application/ai_tool_registry.py` and `application/ai_analyst_service.py`:

1. **Separate `AiMetricStatus` (Metric Validity) from `coverage_status` (Window Completeness):**
   - `AiMetricStatus` is narrowed to **7** metric-validity states: `observed`, `observed_zero`, `not_observed`, `ambiguous_identity`, `withheld`, `incompatible`, and `insufficient_evidence`.
   - `outside_coverage` is moved out of `AiMetricStatus` into a dedicated `CoverageStatus` field (`complete` | `partial` | `outside_coverage`) on source/slice evidence envelopes alongside `covered_from`, `covered_to`, `covered_days`, and `uncovered_days`.
   - Reason: A partial window (e.g., GSC 28/35 days) still produces valid `observed` or `observed_zero` metrics within the covered sub-window while flagging `coverage_status="partial"`, whereas an empty overlap yields `coverage_status="outside_coverage"` with `not_observed` (`null`) metric values. Collapsing window completeness into metric status forced false trade-offs on mixed windows.

2. **Consolidate 10 Nested Tools into 7 Flat-Argument Tools:**
   - Local 4B–8B models exhibit higher schema-adherence reliability with fewer tools and flat primitive/array arguments instead of nested object lists (`targets: [{...}]`) or nested filter objects (`filters: {...}`):
     1. `get_intelligence_context` — `(source_code?)`
     2. `search_unified_products` — `(source_code, date_from, date_to, q?, category?, external_category_id?, status?, stock_status?, sort_by?, sort_dir?, page?, page_size?)`
     3. `get_product_performance` — `(canonical_product_id, source_code, date_from?, date_to?, source_product_id?, gsc_property_code?, ga4_property_code?, ads_account_code?, include_daily_trends=false)` (replaces separate `get_product_detail` + `get_product_performance` calls; returns verified catalog/WPML detail even when dates are omitted)
     4. `compare_products` — `(source_code, canonical_product_ids: list[int], date_from, date_to, metric_ids?, gsc_property_code?, ga4_property_code?, ads_account_code?, include_previous_period=false, include_daily_trends=false)`
     5. `compare_periods` — `(source_code, canonical_product_ids: list[int], date_from, date_to, metric_ids?, gsc_property_code?, ga4_property_code?, ads_account_code?, include_daily_trends=false)`
     6. `compare_cohort` — `(source_code, target_canonical_product_id, cohort_type, date_from, date_to, external_category_id?, category?, cohort_canonical_product_ids?: list[int], status?, stock_status?, min_price?, max_price?, exclude_target=true, metric_ids?, gsc_property_code?, ga4_property_code?, ads_account_code?)`
     7. `get_channel_overview` — `(channel: "gsc" | "ga4" | "ads", code, date_from, date_to, include_daily_trends=false)` (consolidates `get_gsc_overview`, `get_analytics_overview`, `get_ads_overview`)

3. **Strict Evidence & Token Budget Hardening (`<= 8 KiB` + Cumulative Token Accounting):**
   - Tightens the Section 4 `EvidencePayload` cap from `<= 32 KiB` (~8,000+ tokens, which would overflow a `4,096` prompt / `8,192` context budget) to **`<= 8 KiB` (`8,192` bytes) per tool payload**.
   - Adds explicit cumulative prompt-side token accounting in `AiAnalystService`: system instructions + 7 tool schemas + delimited user question + accumulated tool evidence must fit inside `4,096` prompt tokens (with **`<= 2,200` tokens** allocated across all tool results combined per turn, preserving `>= 768` completion tokens and headroom inside `--ctx-size 8192`).
   - Summary-first default: `include_daily_trends` defaults to `false` across performance, comparison, and channel overview tools so multi-day trends never blow the token budget unless explicitly requested for narrow windows.

4. **Trusted Principal Propagation:**
   - Every AI tool execution receives the authenticated request's server-resolved `PrincipalContext` (from `domain/auth.py`) and enforces the same bounded analytical window limits (`<= 180` comparison/cohort days, `<= 366` overview/explorer days) at `application/` boundaries. Model-generated tool arguments can narrow requested stores/properties/dates within caller scope, never widen them.

## Amendment (Phase 6.3 — Provider-Neutral Port & Remote Opt-In Governance)

- Extended by [ADR 0010: Provider-Neutral AI Inference & Evaluation Strategy](0010-provider-neutral-ai-inference.md): orchestration and domain contracts use provider-neutral `LlmClient` and `LlmError` (retaining `LocalLlm*` compatibility aliases), `Settings` enforces explicit fail-closed provider selection without silent local-to-remote fallback, and Phase 7.1B evaluation benchmarks local `llama.cpp` and optional remote providers identically.
