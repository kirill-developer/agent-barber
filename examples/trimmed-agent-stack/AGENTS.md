# AGENTS.md — Canonical Agent Instructions

Non-inferable repository constraints only. All formatting, schema validity, and lint rules are enforced deterministically by `hooks/validate_output.py` and CI linters (do not restate them here).

- **Python tooling:** Use `uv` exclusively.
- **Frontend tooling:** Use `pnpm` inside `web/`.
- **Response style:** Be concise; show diffs and test results.
- **Tests:** Run unit tests before finalizing code changes (`uv run pytest`).
- **Integration DB:** Requires `INTEGRATION_DB_PORT=5544` (non-default CI docker-compose port).
- **Billing rounding:** `src/core/legacy_billing.py` requires `Decimal.ROUND_HALF_UP`; never switch to default banker's rounding.
- **Release tags:** Deploy webhook triggers on `app-vMAJOR.MINOR.PATCH` only (`v*` tags are ignored).
