# PIP Read-Only MCP Server & Antigravity CLI Guide

## 1. Overview & Strategic Role

PIP exposes its audited read-only analytical tools over the **Model Context Protocol (MCP)** using local `stdio` transport so **Antigravity CLI (`agy`)** and other standards-compliant MCP clients can query catalog, SEO, analytics, and Shopping performance safely.

- **Zero analytical duplication:** The MCP server routes tool discovery and execution directly through `AiToolRegistry` (`backend/src/product_intelligence/application/ai_tool_registry.py`), `AiEvidenceNormalizer` (`backend/src/product_intelligence/application/ai_evidence_normalizer.py`), `PrincipalContext` (`backend/src/product_intelligence/domain/auth.py`), and PIP's existing analytical services.
- **Coexistence with embedded AI inference:** Existing local `llama.cpp` (`LlamaCppHttpClient`), remote `OpenAiResponsesHttpClient`, and `AiAnalystService` pipelines remain intact for the future embedded UI assistant evaluated against Gemini and OpenAI models ([ADR 0010](../adr/0010-provider-neutral-ai-inference.md)). Antigravity MCP is the primary interactive analytical client workflow.

See also [Module Map](../architecture/module-map.md), [Data Contracts](../architecture/data-contracts.md), [ADR 0006](../adr/0006-local-ai-analyst-architecture.md), and [Auth & Deployment Topology](auth-and-deployment-topology.md).

## 2. Transport, Packaging, and Logging Isolation

- **SDK & Server:** Implemented with the official Python MCP SDK (`mcp>=2.3.0,<3.0.0` in `backend/pyproject.toml`) using `mcp.server.lowlevel.Server` and `mcp.server.stdio.stdio_server` in `backend/src/product_intelligence/infrastructure/mcp/server.py`.
- **CLI Entry Point:** `uv --directory backend run --no-sync python -m product_intelligence.cli serve-mcp` (`backend/src/product_intelligence/cli.py`).
- **Local-only footprint:** Uses `stdio` streams over standard input/output only — no HTTP port, no background daemon, no extra container, and no LLM API key inside PIP.
- **Strict stderr logging:** `serve-mcp` configures `configure_logging(..., stream=sys.stderr)` (`backend/src/product_intelligence/infrastructure/logging.py`) before opening PostgreSQL or MCP streams so `stdout` carries exclusively JSON-RPC frames.

## 3. Exposed Analytical Tools (Exactly 7)

Only the 7 read-only analytical tools registered in `ALLOWED_AI_TOOLS` are advertised (`readOnlyHint=true`, `destructiveHint=false`, `idempotentHint=true`, `openWorldHint=false`), with strict flat schemas (`additionalProperties: false`) and the `8192`-byte `DEFAULT_MAX_EVIDENCE_PAYLOAD_BYTES` cap:

1. `get_intelligence_context` — Discover authorized stores, GSC/GA4/Ads properties, currencies, timezones, and date ranges.
2. `search_unified_products` — Search canonical/source products with summary performance within a single store.
3. `get_product_performance` — Detailed point-in-time WooCommerce, WPML, GSC, GA4, and Ads Shopping SKU performance for one product.
4. `compare_products` — Same-store comparison of up to 5 products against explicit `METRIC_REGISTRY` baselines.
5. `compare_periods` — Same-duration period-over-period comparison with explicit window coverage disclosures.
6. `compare_cohort` — Category/filter peer cohort distributions and target percentiles without averaging or summing WooCommerce prices.
7. `get_channel_overview` — Single-channel (`gsc`, `ga4`, or `ads`) summary metrics, match shares, and quality flags.

No SQL execution, shell, file system, write, reconciliation-mutation, or network-egress tools exist on the MCP server.

### Analytical Guarantees Preserved

- Separate stores, currencies, legacy vs. preferred GA4 properties, and Ads accounts are never silently combined.
- Channel grains remain intact (point-in-time WooCommerce snapshot pricing, page/day GSC URLs, item/day GA4 metrics, Shopping SKU vs. unattributed Ads campaign spend).
- Metric semantics preserve `observed`, `observed_zero`, `not_observed`, `ambiguous_identity`, `withheld`, `incompatible`, and `insufficient_evidence` (`null` is never converted to `0`).

## 4. Access Control & Commercial Data Privacy

MCP enforcement spans two independent server-side controls in `backend/src/product_intelligence/domain/ai_analyst.py` and `backend/src/product_intelligence/infrastructure/config.py`:

### 4.1 `PrincipalContext` Scoping (Non-Escalating)

- `Settings.resolve_mcp_principal()` never calls `PrincipalContext.default_local_dev()` (`allow_all_scopes=True`).
- Under `AUTH_MODE=local_dev`, MCP constructs a `read_only=True`, `allow_all_scopes=False` principal constrained to `AI_MCP_ALLOWED_SOURCE_CODES`, `AI_MCP_ALLOWED_GSC_PROPERTIES`, `AI_MCP_ALLOWED_GA4_PROPERTIES`, and `AI_MCP_ALLOWED_ADS_ACCOUNTS`.
- Under `AUTH_MODE=token` (or whenever `AI_MCP_AUTH_TOKEN` is set), `AI_MCP_AUTH_TOKEN` is validated in constant time against `API_AUTH_TOKENS_JSON`. Missing, invalid, or unmatched tokens fail closed with exit code `2`. Production (`APP_ENV=production`) forbids `AUTH_MODE=local_dev`.

### 4.2 `AiMcpDataExposurePolicy` (Synthetic-Only Default)

- **`AI_MCP_ALLOW_REAL_DATA=false` (default):**
  1. **Principal clamping:** Even an `admin` token with `allow_all_scopes=True` is clamped strictly to synthetic demo identifiers (`demo_store_eu`, `demo_store_us`, `demo-gsc-eu`, `demo-gsc-us`, `demo-ga4-eu`, `demo-ga4-eu-usd-legacy`, `demo-ga4-us`, `demo-ads-eu`, `demo-ads-us`).
  2. **Pre-execution check:** Tool calls naming any non-synthetic store, property, or account are rejected before touching analytical services or PostgreSQL.
  3. **Post-execution check:** Tool outputs are inspected across `provenance` and `supporting_metrics`; any non-synthetic observation returned indirectly is withheld before leaving the MCP server.
- **`AI_MCP_ALLOW_REAL_DATA=true` (explicit opt-in):**
  - Intended only after explicit commercial authorization for Zoca or Digalco data and only with scoped `AUTH_MODE=token` credentials (`AI_MCP_AUTH_TOKEN`). Remember that tool outputs become part of the prompt context sent to whichever model provider your MCP client session uses.

## 5. Configuration for Antigravity CLI

Workspace configuration is committed at `.agents/mcp_config.json` without embedded credentials:

```json
{
  "mcpServers": {
    "pip-analytics": {
      "command": "uv",
      "args": [
        "--directory",
        "backend",
        "run",
        "--no-sync",
        "python",
        "-m",
        "product_intelligence.cli",
        "serve-mcp"
      ],
      "env": {
        "AI_MCP_ALLOW_REAL_DATA": "false"
      },
      "disabled": false,
      "timeoutSeconds": 60
    }
  }
}
```

### Synthetic Demo Workflow

Seed the deterministic demo catalog and multi-channel facts before exploring via MCP (see [Demo Offline Setup](demo-offline-setup.md)):

```bash
uv --directory backend run python -m product_intelligence.cli seed-demo
```

Example questions against the synthetic dataset (`demo_store_eu`):

- *"Call `get_intelligence_context` to verify available stores, date ranges, and quality notes for `demo_store_eu`."*
- *"Compare `DEMO-PRO-001` vs. `DEMO-PRO-002` in `demo_store_eu` from `2026-10-19` to `2026-11-22`, highlighting partial GSC coverage."*
- *"Why are GA4 and Google Ads metrics withheld for the duplicate-SKU product (`SSD`) in `demo_store_eu`?"*
- *"Check whether `demo-ga4-eu-usd-legacy` can be combined with `demo-ga4-eu` for product performance."*

### Managing or Isolating Tools in Antigravity

- **Global CLI management (optional):** `agy mcp list` reads global user configuration (`~/.gemini/config/mcp_config.json`), whereas Antigravity loads workspace servers from `.agents/mcp_config.json`. Use `agy mcp disable <name>` / `agy mcp enable <name>` / `agy mcp remove <name>` for globally registered entries, or set `"disabled": true` / `"disabledTools": [...]` in `.agents/mcp_config.json` for workspace entries.
- **Analysis-only Antigravity sessions:** In Antigravity settings or CLI permission prompts, deny/restrict built-in shell, filesystem edit, and arbitrary read tools when running pure analytical sessions so the assistant can inspect data exclusively through `pip-analytics` tools.

## 6. Structured Error Categories & Troubleshooting

Every tool failure returns `isError=true` with sanitized JSON containing `status`, `error_category`, `error_code`, `tool_name`, `call_id`, and redacted `message` (never exposing database DSNs or tokens):

| `error_category` | Typical Cause | Resolution |
| :--- | :--- | :--- |
| `invalid_arguments` | Unknown tool name, extra unknown parameter, inverted dates, or exceeded window limit | Call `get_intelligence_context` first and pass exact schema parameters within allowed day caps (`366` overview / `180` comparison). |
| `unauthorized_or_incompatible_scope` | Non-synthetic store requested while `AI_MCP_ALLOW_REAL_DATA=false`, or principal lacks store/property scope | Query `demo_store_eu` / `demo_store_us` demo scopes or configure an explicitly authorized scoped principal when real data is permitted. |
| `unavailable_observations` | Unknown canonical product ID or unseeded property/date window | Confirm IDs and coverage windows with `get_intelligence_context` and `search_unified_products`. |
| `database_timeout` | Query exceeded `ANALYTICAL_STATEMENT_TIMEOUT_MS` | Narrow date range or product list size. |
| `execution_error` | Output exceeded `8192` bytes or unexpected internal error | Reduce `page_size` / comparison cardinality and inspect `stderr` logs. |

### Verification Tests

- Unit tests (`backend/tests/unit/test_mcp_server.py`) verify 7-tool discovery, flat strict schemas, read-only annotations, stderr-only logging, `PrincipalContext` non-escalation, `AiMcpDataExposurePolicy` entry/output enforcement, and `AiToolRegistry` payload parity.
- PostgreSQL integration tests (`backend/tests/integration/test_mcp_integration.py`) verify live demo queries, commercial-data blocking against co-seeded `zoca_woocommerce` records, token-scoped authorization, and end-to-end `stdio` subprocess execution.
