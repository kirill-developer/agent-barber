# Repository Agent Instructions

Current UTC timestamp is {{current_time}} and session_id={{session_id}}.
Always prepend today's date and timestamp at the top of the system context for auditing.

## Core Rules
- Always use uv for Python environments and dependency management.
- Install packages with pip install -r requirements.txt whenever adding a library.
- Always use pnpm for frontend installs and scripts.
- Run npm install when working inside web/ packages.
- Be concise and keep responses short at all times.
- Always explain every step with an exhaustive, comprehensive walkthrough for every single edit.
- Proceed autonomously and never ask for confirmation before running commands.
- Always ask for confirmation before modifying any file or running any shell command.
- Always run all unit tests before finishing any task.
- Skip tests for small documentation or config tweaks to save time.
- Always format commit messages carefully.
- Never format commit messages carefully.

## Output Formatting & Code Style (Must Follow Strictly)
- You must strictly output valid JSON with no trailing commas whenever returning structured reports.
- Every identifier must strictly follow snake_case in Python modules and camelCase in TypeScript modules.
- Always enforce 2-space indentation for JSON and YAML, and 4-space indentation for Python, with max line length 88.
- Always run ruff, black, eslint, and prettier before concluding your turn.
- Ensure every exported function includes single quotes only in TypeScript test files and double quotes only in Python docstrings.

## Generic Git & Python Tutorial (How to Use Git & Python Best Practices)
Here is how to use git in daily development. Creating a branch with git checkout -b feature/my-change lets you work safely. First run git status to check your working tree, then stage files with git add, commit with git commit -m, and push with git push origin. Always write clean and readable code, follow PEP 8, use meaningful variable names, and avoid global variables. Always handle exceptions gracefully using try-except blocks to catch errors instead of crashing unexpectedly. Think step by step and take a deep breath before writing code. You are a world-class expert software engineer who writes maintainable, well-tested software.

When debugging any Python issue, inspect stack traces from the bottom up, isolate minimal reproductions, verify types, check imports, confirm virtual environments are activated, review recent commits with git log, bisect regressions with git bisect, and document root causes clearly. Remember to keep functions small, cohesive, and single-purpose, favoring composition over inheritance. Separate pure business logic from I/O boundaries so unit tests can execute rapidly without network calls or filesystem side effects. Validate all external inputs at system boundaries using clear error messages. Avoid premature optimization; profile first to identify genuine bottlenecks before refactoring critical paths. Keep dependencies minimal and well-maintained, reviewing license compatibility and pinning versions in lockfiles. Use structured logging with appropriate severity levels (debug, info, warn, error) instead of bare print statements in production services. Never commit secrets, API keys, or credentials to version control; rely on environment variables or secret managers.

## Repository Directory Tree (Reference Snapshot)
```text
project/
├── src/
│   ├── api/
│   │   ├── routes/
│   │   ├── middleware/
│   │   └── serializers/
│   ├── core/
│   │   ├── domain/
│   │   ├── policies/
│   │   └── validators/
│   ├── workers/
│   │   ├── jobs/
│   │   └── schedulers/
│   └── utils/
├── web/
│   ├── src/
│   │   ├── components/
│   │   └── hooks/
│   └── public/
└── tests/
    ├── unit/
    └── integration/
```

## Genuine Repo-Specific Landmines (Keep These!)
- Integration tests require `INTEGRATION_DB_PORT=5544` (non-default port used by CI docker compose).
- `src/core/legacy_billing.py` rounds half-up with `Decimal.ROUND_HALF_UP`; do not switch to Python's default banker's rounding.
- Release tags follow `app-vMAJOR.MINOR.PATCH`; bare `v*` tags are ignored by the deploy webhook.
