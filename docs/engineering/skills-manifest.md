# Engineering Skills Manifest & Precedence

This document records the provenance, licensing, update procedure, and precedence rules for all project-scoped Antigravity skills under `.agents/skills/`.

## 1. Installed Skills Inventory

| Skill | Origin | Source & Pinned Revision | License | Installed Files |
| :--- | :--- | :--- | :--- | :--- |
| `architecture-review` | Custom (Project) | In-repo | Project | `.agents/skills/architecture-review/SKILL.md` |
| `security-review` | Custom (Project) | In-repo (OWASP ASVS 5.0 / API Top 10) | Project | `.agents/skills/security-review/SKILL.md`, `references/owasp-checklist.md` |
| `test-engineering` | Custom (Project) | In-repo | Project | `.agents/skills/test-engineering/SKILL.md` |
| `accessibility-review` | Custom (Project) | In-repo (WCAG 2.2 AA) | Project | `.agents/skills/accessibility-review/SKILL.md` |
| `react-best-practices` | External (Vercel) | `https://github.com/vercel-labs/agent-skills` (`1a2c79d4e6c4a2283dc2c614b6538cbe1ed5ca62`, 2026-10-27) | MIT | `.agents/skills/react-best-practices/SKILL.md` (SPA-adapted), `metadata.json`, `rules/` |
| `frontend-design` | External (Anthropic) | `https://github.com/anthropics/skills` (`1780c5e5a552fd4d1c9d6a7b0cab26b0c2bef064`, 2026-11-14) | Apache-2.0 | `.agents/skills/frontend-design/SKILL.md`, `LICENSE.txt` |
| `ui-ux-pro-max` | External (NextLevelBuilder) | `https://github.com/nextlevelbuilder/ui-ux-pro-max-skill` (`ui-ux-pro-max-cli@2.15.0`, repo `d643997c82e94742dd3bee43210b0198e8bbba3d`) | MIT | `.agents/skills/ui-ux-pro-max/SKILL.md`, `data/`, `scripts/` |

### Supply-Chain & Update Procedure
- **No global installs**: All skills live under `.agents/skills/` and are versioned in Git.
- **No blind remote scripts**: External updates must be shallow-cloned to a temporary directory, diffed for suspicious scripts/network calls/rule conflicts, and then applied:
  - `ui-ux-pro-max`: `npx --yes ui-ux-pro-max-cli@<pinned-version> init --ai antigravity --offline`
  - `frontend-design` / `react-best-practices`: copy updated files from the audited commit and re-verify the React + Vite SPA scope note in `react-best-practices/SKILL.md`.
- **Supporting script verification**: `python3 .agents/skills/ui-ux-pro-max/scripts/search.py "analytics dashboard" --domain style -n 2` runs offline using local CSV data in `.agents/skills/ui-ux-pro-max/data/`.

## 2. Precedence & Role Separation

1. **Automated Tooling** (`ruff`, `pyright`, `eslint`, `prettier`, `tsc`, `pytest`, `vitest`, CI): Enforces objectively testable formatting, typing, linting, and regression checks.
2. **Global & Scoped Rules** (`AGENTS.md`, `.agents/rules/*.md`): Non-negotiable architectural, security, stack, and testing invariants. **Always take priority over skill advice.**
3. **Skills** (`.agents/skills/<name>/SKILL.md`): On-demand reusable procedures and domain expertise. Skills must never override `AGENTS.md` boundaries, TypeScript strictness, or WCAG 2.2 AA accessibility.

## 3. Design Skills: `frontend-design` vs `ui-ux-pro-max`

These two skills are **complementary**, not competing:

| Aspect | `ui-ux-pro-max` | `frontend-design` |
| :--- | :--- | :--- |
| **Primary Role** | Data-driven design-system exploration, dashboard patterns, chart selection, color/font pairings, responsive & interaction checklists | Aesthetic direction, visual hierarchy, typography discipline, copywriting clarity, avoiding generic AI templates |
| **When to Activate** | Choosing dashboard layouts, data visualizations, palette/typography tokens, or querying `search.py` for stack/UX patterns | Shaping page composition, visual identity, spacing, and UI copy once the layout/data needs are clear |
| **Explicit Invocation** | Ask to "use `ui-ux-pro-max` to explore dashboard/chart patterns" or run `search.py` | Ask to "use `frontend-design` to refine visual hierarchy and copy" |

**Conflict resolution**: `AGENTS.md` / `security.md` / `frontend-react.md` > `accessibility-review` (WCAG 2.2 AA) > `react-best-practices` (SPA performance) > `ui-ux-pro-max` & `frontend-design` (design intelligence).
