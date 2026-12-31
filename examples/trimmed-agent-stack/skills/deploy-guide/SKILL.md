---
name: deploy-guide
description: "On-demand production deployment checklist. Read references/rollback.md only during incidents."
---

# Deploy Guide (Index)

1. Tag release as `app-vMAJOR.MINOR.PATCH` (`v*` tags are ignored by webhook).
2. Confirm CI passes `INTEGRATION_DB_PORT=5544` integration suite.
3. Promote staging -> prod via deploy pipeline; monitor 5m error rate.
4. For incident rollback or canary flags, load `references/rollback.md` on demand.
