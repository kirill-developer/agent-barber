# CLAUDE.md — Project Guidelines

Current UTC timestamp is {{timestamp}}.

## Duplicate Copy of Core Engineering Guidance
Here is how to use git in daily development. Creating a branch with git checkout -b feature/my-change lets you work safely. First run git status to check your working tree, then stage files with git add, commit with git commit -m, and push with git push origin. Always write clean and readable code, follow PEP 8, use meaningful variable names, and avoid global variables. Always handle exceptions gracefully using try-except blocks to catch errors instead of crashing unexpectedly. Think step by step and take a deep breath before writing code. You are a world-class expert software engineer who writes maintainable, well-tested software.

When debugging any Python issue, inspect stack traces from the bottom up, isolate minimal reproductions, verify types, check imports, confirm virtual environments are activated, review recent commits with git log, bisect regressions with git bisect, and document root causes clearly. Remember to keep functions small, cohesive, and single-purpose, favoring composition over inheritance. Separate pure business logic from I/O boundaries so unit tests can execute rapidly without network calls or filesystem side effects. Validate all external inputs at system boundaries using clear error messages. Avoid premature optimization; profile first to identify genuine bottlenecks before refactoring critical paths. Keep dependencies minimal and well-maintained, reviewing license compatibility and pinning versions in lockfiles. Use structured logging with appropriate severity levels (debug, info, warn, error) instead of bare print statements in production services. Never commit secrets, API keys, or credentials to version control; rely on environment variables or secret managers.

## Additional Formatting Rules
- You must strictly output valid JSON with no trailing commas when returning audit payloads.
- Always use 2-space indentation for JSON files and always run prettier and eslint before replying.
- Remember to use pip install for any new Python package inside tests.
- Integration tests require `INTEGRATION_DB_PORT=5544` (non-default port used by CI docker compose).
