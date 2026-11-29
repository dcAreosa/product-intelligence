---
name: accessibility-review
description: >-
  Audit React UI components, pages, forms, and data visualizations against WCAG
  2.2 Level AA. Use when building or reviewing frontend UI, forms, error states,
  loading indicators, keyboard navigation, or charts.
---

# Accessibility Review (WCAG 2.2 AA)

Evaluate frontend UI against **WCAG 2.2 Level AA** standards. Accessibility requirements take precedence over purely visual preferences.

## Review Checklist

1. **Semantic Structure & Landmarks (1.3.1, 2.4.1)**:
   - Use `<main>`, `<header>`, `<nav>`, `<section>`, and ordered headings (`h1` -> `h2` -> `h3`, single `h1` per page).
   - Use native `<button>` for actions and `<a href>` for navigation; never clickable `<div>`/`<span>`.
2. **Keyboard Access & Focus (2.1.1, 2.4.7, 2.4.11, 2.4.12)**:
   - Every interactive control is reachable via `Tab`/`Shift+Tab` and operable with `Enter`/`Space`.
   - Visible focus indicator (`:focus-visible`) with sufficient contrast; focus is not obscured by sticky headers.
   - Modals/drawers trap focus while open and restore focus on close.
3. **Color Contrast & Visual Independence (1.4.1, 1.4.3, 1.4.11)**:
   - Normal text >= **4.5:1**, large text (>= 18pt / 14pt bold) >= **3:1**, UI components/focus rings >= **3:1**.
   - Never convey status (e.g., healthy/degraded/error) by color alone—pair with text, icons, or labels.
   - Respect `prefers-reduced-motion: reduce`.
4. **Forms, Errors & Loading States (3.3.1, 3.3.2, 4.1.3)**:
   - Every input has a programmatic `<label for>` (not placeholder-only).
   - Error messages use `role="alert"` or `aria-describedby` linked to the invalid field and explain how to fix the issue.
   - Loading and status updates use `role="status"` or `aria-live="polite"` without stealing focus.
5. **Responsive Design & Charts (1.4.4, 1.4.10, 1.1.1)**:
   - Reflow cleanly at 320px width and 200% text zoom without horizontal scrolling or clipped text.
   - Charts/visualizations provide a nonvisual alternative (accessible summary, `aria-label`/caption, or toggleable data table) and colorblind-safe palettes.

## Verification Procedure

1. **Automated**: Check Vitest/Testing Library queries (`getByRole`, `getByLabelText`) and `eslint` / `tsc` checks.
2. **Manual**: Tab through all interactive elements, verify `:focus-visible`, test 320px mobile viewport, and inspect computed contrast ratios.

## Output Format

Report findings ranked by severity (**Critical**, **High**, **Medium**, **Low**) with WCAG 2.2 criterion, file/line, and concrete fix.
