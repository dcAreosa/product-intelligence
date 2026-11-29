# Security Rules

Core security constraints for every change (see `AGENTS.md` Section 4 and `docs/engineering/auth-and-deployment-topology.md` for details):

- **No secrets in Git or logs:** Keep `.env` untracked; never log DB passwords, connection strings, bearer tokens, consumer keys/secrets, or PII.
- **Least privilege & local defaults:** Bind dev containers/ports to `127.0.0.1`; rely on Vite/Nginx `/api` proxies instead of wildcard CORS.
- **Fail-closed auth & read-only HTTP:** Enforce server-resolved `PrincipalContext` (`AUTH_MODE=token` required in production) and read-only DB sessions; never expose catalog/reconciliation write endpoints over HTTP.
- **Strict validation & safe SQL/LLM boundaries:** Validate inputs with Pydantic v2 / TS checks; use parameterized SQLAlchemy `select()` only; wrap untrusted text for LLM prompts and forbid silent local-to-remote LLM fallback (`docs/adr/0010-provider-neutral-ai-inference.md`).
