# PIP Phase 8B — Authoritative Frontend Specification Index

- **Status:** **Authoritative for Phase 8B Implementation** (Phase 8B.0 Decision Closure Complete)
- **Date:** 2026-11-27
- **Repository Baseline:** `HEAD 19c2602` (`main`)
- **Accepted Component-Stack ADR:** [`docs/adr/0011-frontend-design-system-and-component-stack.md`](../../adr/0011-frontend-design-system-and-component-stack.md) (**Accepted** — Mantine v8 + TanStack Table + Recharts + React Router v7 + TanStack Query v5 + Zod)

---

## 1. Authoritative Implementation Documents (Start Here for Phase 8B.1–8B.6)

All Phase 8B frontend engineering work MUST follow these five specification documents together with **ADR 0011**:

| Document | Scope & Authority |
| :--- | :--- |
| [`docs/adr/0011-frontend-design-system-and-component-stack.md`](../../adr/0011-frontend-design-system-and-component-stack.md) | **Accepted ADR** locking Mantine v8 (`AppShell`), TanStack Table, lazy-loaded Recharts, React Router v7, TanStack Query v5, Zod, component ownership, and WCAG 2.2 AA token rules. |
| [`01-decisions-and-architecture.md`](01-decisions-and-architecture.md) | Accepted, revised, and deferred product/technical decisions (`SD-01`..`SD-09` & Phase 8B.0 amendments): `Products` default landing, Overview/Store Pulse promotion criteria, `Selected Store` vs `All Stores Catalog`, capability-driven catalog-only mode, read-only Stewardship, deferred DAM `?embed=1`, query-specific data freshness policy, and deferred Embedded AI. |
| [`02-ia-journeys-and-screens.md`](02-ia-journeys-and-screens.md) | Approved Task-Centered Hub-and-Spoke IA (`Products`, `Channels`, `Overview / Store Pulse`, `Data Stewardship` + 5 supporting workspaces), intended user roles, 13 prioritized analytical journeys, Screen Responsibility Matrix, and 9-transition Contextual Discoverability Matrix. |
| [`03-navigation-state-and-contracts.md`](03-navigation-state-and-contracts.md) | Production Navigation & State Ownership Contract (URL state vs TanStack Query cache vs transient state vs localStorage), 9 required production acceptance test scenarios, Comparison & Cohort selection/KPI rules, Prototype-vs-Production Discrepancy Matrix, and canonical `seed-demo` fixture strategy. |
| [`04-analytical-semantics-a11y-and-api.md`](04-analytical-semantics-a11y-and-api.md) | Corrected Analytical Presentation Conventions (`0` without `(0 obs)`, `not_observed`, `withheld`/`ambiguous_identity`, `incompatible`, `insufficient_evidence`, `partial` coverage, row-owned comparison units, revenue semantics), Mantine v8 WCAG 2.2 AA & Desktop/Mobile density contracts, and consolidated OpenAPI v1 (`32` routes) + `API-01`..`API-11` gap register. |
| [`05-phase-8b-roadmap.md`](05-phase-8b-roadmap.md) | Final 6-stage implementation sequence (`8B.1` through `8B.6`) with concrete acceptance criteria, reviewable browser outputs, and API-gap ownership. |

---

## 2. Historical Research & Superseded Proposals (Preserved for Traceability)

The earlier discovery, audit, and design exploration documents under `docs/ux-redesign/00-governance/` through `07-independent-review/` remain **intact as historical research**. Where an earlier proposal conflicts with Phase 8B.0 decisions, this `08-phase-8b-specification/` directory and **ADR 0011** take precedence:

| Historical Document / Area | Current Status | What Changed in Phase 8B.0 |
| :--- | :--- | :--- |
| [`../README.md`](../README.md) & [`../EXECUTIVE-SUMMARY.md`](../EXECUTIVE-SUMMARY.md) | **Historical Research** (audit findings remain valid) | Superseded on component-library proposal (`shadcn/ui` -> **Mantine v8**) and default landing (`Overview` -> **`Products`**). |
| [`../02-current-state-audit/`](../02-current-state-audit/findings-register.md) & [`../07-independent-review/`](../07-independent-review/performance-investigation.md) | **Valid Baseline Evidence** | All 21 audit findings, live API latency measurements (`~9–31ms` SQL vs Python ORM serialization), and correctness bugs (`DATA-01`, `VIZ-02`, `RESP-01`, etc.) remain valid inputs to Phase 8B. |
| [`../03-external-research/frontend-technology-landscape.md`](../03-external-research/frontend-technology-landscape.md) | **Partially Superseded** | Historical `shadcn/ui` (Radix + Tailwind v4) preference is **superseded by Accepted ADR 0011** (Mantine v8 + TanStack Table). |
| [`../04-requirements/analytical-integrity.md`](../04-requirements/analytical-integrity.md) & [`ux-requirements.md`](../04-requirements/ux-requirements.md) | **Valid (Amended)** | Remains valid, amended by `04-analytical-semantics-a11y-and-api.md` (clean `0` formatting without `(0 obs)`, row-owned comparison units, and explicit revenue semantics). |
| [`../04-requirements/api-dependencies.md`](../04-requirements/api-dependencies.md) | **Extended** | Consolidated and expanded with `API-09`, `API-10`, and `API-11` plus 7-point impact analysis in [`04-analytical-semantics-a11y-and-api.md`](04-analytical-semantics-a11y-and-api.md). |
| [`../04-requirements/open-product-questions.md`](../04-requirements/open-product-questions.md) | **Resolved / Deferred** | All open questions (`SD-01`..`SD-09`) are formally closed or explicitly deferred in [`01-decisions-and-architecture.md`](01-decisions-and-architecture.md). |
| [`../05-design/ia-directions.md`](../05-design/ia-directions.md) | **Superseded** | Superseded by the approved **Task-Centered Hub-and-Spoke IA** (`Products` default) in [`02-ia-journeys-and-screens.md`](02-ia-journeys-and-screens.md). |

---

## 3. Non-Negotiable Implementation Guardrails

1. **No production code changes during Phase 8B.0:** This specification closes product and architecture decisions; Stage 8B.1 begins only after explicit product-owner review.
2. **Preserve backend and analytical invariants:** Respect `METRIC_REGISTRY` (`ADR 0005`), read-only HTTP semantics (`ADR 0003`, `ADR 0009`), store/property/currency isolation (`ADR 0004`), and `frontend/src/api/generated/schema.ts` as the single wire contract.
3. **Zero fabrication:** Never claim unimplemented backend endpoints, client-side single-page sorting as dataset ranking, or prototype fixtures as live API integration.
