---
trigger: model_decision
description: "Apply when designing, creating, or refactoring backend modules, layer boundaries (domain/application/infrastructure/api), or HTTP API routes."
---

# Architecture Rule Pointer

Canonical layer boundaries (`api -> application -> domain <- infrastructure`), interface (`Protocol`) guidelines, and `/api/v1` contract rules live in:

- Root invariants: `AGENTS.md` (Sections 2 & 3)
- Layer-specific instructions: `backend/src/product_intelligence/{domain,application,infrastructure,api}/AGENTS.md`
- System map & extension procedures: `docs/architecture/module-map.md` and `docs/architecture/extension-guides.md`
- Automated boundary fitness tests: `backend/tests/unit/test_architecture_boundaries.py`
