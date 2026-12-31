---
name: code-review
description: "Repo-specific code review checklist (non-inferable landmines only)."
---

# Code Review (Index)

- Verify `src/core/legacy_billing.py` retains `Decimal.ROUND_HALF_UP`.
- Confirm formatting/JSON checks ran via `hooks/validate_output.py` and CI linters.
- Keep diffs scoped; require regression test for bug fixes.
