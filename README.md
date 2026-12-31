# Agent Barber (`agent-barber`)

![Agent Barber](assets/agent-barber-banner.jpg)

Give your bloated AI agent a haircut. A read-only, zero-dependency context linter and prompt-cache cost auditor for AI agent repos, inspired by TRIZ trimming.

- **See hidden per-turn spend in <2s:** breaks down eager prefix tokens (sent every turn), on-demand skill bodies, and deferred MCP tools across `AGENTS.md`, `CLAUDE.md`, `SKILL.md`, `.cursor/rules`, `.mcp.json`, and exported MCP schemas.
- **Catch silent quality and cost bugs before deploy:** flags conflicting rules (`CLASH`), prompt-cache prefix busters (`CACHE`), cross-file duplicates (`DUP`), oversized skill docs (`BLOAT`), prose-enforced validators (`REASGN`), and dead or oversized trace tools (`TRACE`).
- **Protect your 75-90% prompt-cache discount:** mid-loop prompt compression mutates cached prefixes (needing >11.5 turns at 50% cut or >46.0 turns at 20% cut just to break even on Anthropic's 5m TTL). Trimming at design time lowers input cost from turn 1 with zero added latency.

> Read-only by design: `agent-barber` never edits your files. It reports what to delete, move to code or hooks, or defer to on-demand loading, plus the input-token cost impact.

## Real-World Repository Benchmarks (`--harness claude-code`)

Audited five public GitHub repositories plus one anonymized private dogfood repo before and after trimming (Python 3.9+, zero third-party deps):

| Repository | Runtime | Artifacts | Hooks | Eager Tok | On-Demand Tok | Prefix Score | Library Score | Findings |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **`anthropics/skills`** | `0.59s` | 20 | 0 | 2,553 | 74,604 | **100 / 100** | **70 / 100** | 14 `BLOAT`, 1 `DUP` (`claude-api` = 30,208 tok) |
| **`openai/codex`** | `2.35s` | 13 | 0 | 2,492 | 11,542 | **100 / 100** | **85 / 100** | 3 `BLOAT` (`imagegen` 4,545 tok, `skill-creator` 3,332 tok) |
| **`anthropics/claude-code`** | `0.97s` | 5 | 1 | 690 | 1,887 | **100 / 100** | **100 / 100** | 0 |
| ***(private repo, before)*** | `1.25s` | 132 | 0 | 7,470 | 74,203 | **96 / 100** | **41 / 100** | 12 `BLOAT`, 56 `DUP` across template skill packs |
| ***(private repo, after trim)*** | `0.87s` | 95 | 0 | **5,730 (-23.3%)** | **43,091 (-41.9%)** | **96 / 100** | **56 / 100 (+15)** | 6 `BLOAT`, 25 `DUP` (-54% findings; -9.4% input cost vs +15.1% worse for mid-loop cut) |
| **`kirill-developer/token0-watchdog`** | `0.13s` | 0 | 0 | 0 | 0 | **N/A** | **N/A** | `no_artifacts` (no agent context files or exported MCP schemas) |
| **`EktaCore/mcp-server`** | `0.10s` | 0 | 0 | 0 | 0 | **N/A** | **N/A** | `no_artifacts` (TS server source; no exported JSON schemas) |

Notes:
- `anthropics/skills` has a lean eager prefix (2,553 tok), while 14 of 20 official `SKILL.md` bodies exceed 1,500 tokens, led by `skills/claude-api/SKILL.md` (30,208 tok).
- `openai/codex` keeps eager `AGENTS.md` context small (2,492 tok); 3 sample skills exceed 1,500 tokens.
- `anthropics/claude-code` finds `CLAUDE.md`, `.claude/commands/*.md`, and 1 top-level agent hook (`100 / 100`).

## How It Works

Every turn sends a set of static instructions (`AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md`, `.clinerules`, `.windsurfrules`, `.cursor/rules/*.mdc`, `.github/copilot-instructions.md`, `SKILL.md`, and MCP tool schemas). Over time those files pick up contradictions, duplicated blocks, unused tools, generic tutorials, and prose rules better enforced by code.

Runtime prompt compressors edit context mid-conversation. Providers discount cached prompt prefixes by 75-90% (prompt caching / KV-cache), so mutating that prefix mid-loop triggers a cache rewrite. On Anthropic's 5-minute TTL, a mid-loop rewrite needs >11.5 turns (at 50% cut) or >46.0 turns (at 20% cut) just to break even on input tokens, before compressor cost or added TTFT latency.

`agent-barber` checks your static config before you deploy in 3 steps:
1. **Inventory by lifecycle:** splits Eager Prefix Tokens (sent every turn), On-Demand Skill Tokens (`SKILL.md` bodies loaded when triggered), and Deferred MCP Tokens (`defer_loading: true` tool definitions loaded on demand).
2. **Flag issues (inspired by TRIZ trimming):**
   - **Harm Elimination (Contradiction / Separation):** conflicting rules (`CLASH`) and dynamic timestamps inside static prefixes (`CACHE`).
   - **Delete (Task 1):** duplicate cross-file blocks (`DUP`), oversized always-on instructions (`BLOAT`), and unused tools from traces (`TRACE`).
   - **Reassign (Task 2):** prose rules acting as JSON/format validators (`REASGN`), bloated eager MCP schemas (`defer_loading: true`), and oversized tool outputs (`TRACE`).
   - **Self-Deliver (Task 3):** generic tutorials and large pasted directory trees the model already knows (`SELF`).
   - **Segmentation / Lazy Loading:** oversized `SKILL.md` bodies that should split into a slim index and reference files (`BLOAT`, `cache: on_demand`).
3. **Deduplicated savings and input-token math:** caps savings per file/tool pool so totals never exceed 100% of a pool, respects provider minimum cacheable prefix thresholds (1,024-2,048 tokens), and compares cached multi-turn input-token cost (output tokens excluded).

## Quick Start

```bash
# Run from a local checkout (zero dependencies, Python 3.9+)
PYTHONPATH=src python3 -m agent_barber audit . --harness claude-code --out reports/audit.md

# Or run via uvx from a local checkout (no manual install)
uvx --from . agent-barber audit . --harness claude-code

# Compare before vs. after (pass --after-trace to re-verify TRACE-* findings)
PYTHONPATH=src python3 -m agent_barber compare examples/bloated-agent-stack examples/trimmed-agent-stack \
  --trace examples/bloated-agent-stack/sample_trace.jsonl \
  --harness claude-code \
  --out reports/benchmark_before_after.md

# CI gate (exits 1 if Prefix Hygiene Score < 80 or no artifacts found; exits 2 on missing paths)
PYTHONPATH=src python3 -m agent_barber audit . --fail-below 80 --format json

# Optional: install exact tokenizer (tiktoken cl100k_base)
pip install -e ".[exact]"
```

Once published to PyPI, `uvx agent-barber audit .` will work directly without `--from .`.

## Concrete Remediation Example

Before (all niche MCP servers loaded eagerly on every turn):
```json
{ "mcpServers": { "jira": { "command": "npx", "args": ["-y", "@example/mcp-jira"] } } }
```

After (moved out of the eager prefix via `defer_loading: true`):
```json
{ "mcpServers": { "jira": { "command": "npx", "args": ["-y", "@example/mcp-jira"], "defer_loading": true } } }
```

## Scoring Formula & Pricing Presets

### Two Orthogonal Scores (0-100; `N/A` when 0 artifacts found)
- **Prefix Hygiene Score** (gated by `--fail-below`): starts at `100` and deducts only for eager/prefix issues (no unverified hook/defer bonuses): `Harmful` (`CLASH`/`CACHE`) high `-12` / med `-7`; eager `BLOAT` high `-10` / med `-5`; eager `DUP` high `-8` / med `-4`; `Poorly Controlled` (`REASGN`) `-6`; eager `TRACE` `-7`; eager `SELF` `-4`; eager size `>4,000` tok `-4` or `>8,000` tok `-8`.
- **On-Demand Library Score** (lazy harnesses with skills only): starts at `100` with smooth saturating category penalties so partial cleanups raise the score: `BLOAT` up to `-40` (`40 * raw / (raw + 40)`), `DUP` up to `-40` (`40 * raw / (raw + 80)`), other `on_demand` issues up to `-20` (`20 * raw / (raw + 25)`).

### Input-Token Pricing Presets (`--model`, input tokens only)

| Preset | Base Input ($/MTok) | Cache Write | Cache Read | Min Cache Prefix |
| :--- | :---: | :---: | :---: | :---: |
| `claude_sonnet` *(default)* | `$3.00` | `1.25x` | `0.10x` (90% off) | `1,024` tok |
| `openai_gpt41` | `$2.00` | `1.00x` | `0.25x` (75% off) | `1,024` tok |
| `gemini_25_pro` | `$1.25` | `1.00x` | `0.10x` (90% off) | `2,048` tok |

Default loop assumptions: `--turns 30`, `--append-tokens 600`; compressor estimate `$0.15/MTok` input, `$0.60/MTok` output.

## Harness Modes (`--harness`, default: `claude-code`)

- `claude-code`, `antigravity`, `codex`, `cursor`: treat `SKILL.md` bodies as on-demand (only YAML frontmatter/index counts toward eager prefix tokens).
- `generic`: counts full `SKILL.md` bodies as eager.

## Supported Trace Formats (`--trace`)

`--trace` auto-detects five formats (tested against a real Antigravity session log and fixtures under `examples/traces/`):

| Format (`trace_format`) | Description | Example fixture |
| :--- | :--- | :--- |
| `antigravity` | Antigravity `transcript.jsonl` (`PLANNER_RESPONSE`/`GENERIC` tool outputs + measured KV-cache telemetry) | `examples/traces/antigravity_transcript.jsonl` |
| `claude_code` | Claude Code JSONL (`type`: `assistant`/`user`, `tool_use`/`tool_result` with `tool_use_id` mapping) | `examples/traces/claude_code_session.jsonl` |
| `api_log` | OpenAI / Anthropic API JSON or JSONL (`messages`/`input`/`output`, `tool_calls`, optional `tools`) | `examples/traces/api_log.json` |
| `otel_langfuse` | Langfuse / OpenTelemetry JSON (`observations`/`spans` with `TOOL` type or explicit `tool_name`) | `examples/traces/langfuse_trace.json` |
| `generic` | Minimal JSONL trace format | `examples/bloated-agent-stack/sample_trace.jsonl` |

## Synthetic Demo Fixture

[`reports/benchmark_before_after.md`](reports/benchmark_before_after.md) compares `examples/bloated-agent-stack` against `examples/trimmed-agent-stack` (`claude-code`, `claude_sonnet`, 30 turns, `+600` tok/turn):
- Prefix Hygiene Score: `0` -> **`100 / 100`** | On-Demand Library Score: `88` -> **`100 / 100`** (`+12`)
- Eager Prefix Tokens: `10,430` -> **`742`** (`-92.9%`) | On-Demand Skill Tokens: `4,118` -> `141` | Deferred MCP Tokens: `0` -> `1,429`
- Input-token cost / 10k sessions: `$2,681.84` -> **`$1,495.71`** (`-44.2%`, vs. `$2,023.73` / `-24.5%` for an equal 90% midpoint runtime rewrite; `TRACE-*` items are listed under *Not Re-Verified* without `--after-trace`).

## Integrations (Experimental)

### GitHub Action (`action.yml`)
```yaml
- name: Audit agent context stack
  uses: kirill-developer/agent-barber@v0.1.0   # replace with tagged release once published
  with:
    path: "."
    harness: "claude-code"
    model: "claude_sonnet"
    turns: "30"
    append-tokens: "600"
    fail-below: "80"
```

### Optional Agent Skill (`skills/agent-barber/SKILL.md`)
Copy or symlink `skills/agent-barber` into your agent's skills directory (example for Gemini/Antigravity):
```bash
mkdir -p ~/.gemini/config/skills
ln -s "$(pwd)/skills/agent-barber" ~/.gemini/config/skills/agent-barber
```

## Security & Scope Notes
- **Symlinks disabled by default** (safe for untrusted repos and CI); skipped symlinks are noted in the report. Pass `--follow-symlinks` to audit symlinked local skill directories (such as `~/.gemini/config/skills` or `~/.claude/skills` managed by `npx skills` or `ln -s`), with cycle detection and file-size caps enforced.
- **Markdown/HTML escaping** protects `$GITHUB_STEP_SUMMARY` from injection via untrusted repo strings.
- **Known limits:** heuristic tokenizer unless `tiktoken` (`cl100k_base`) is installed; audits config files and exported MCP JSON schemas rather than TS/Python MCP server source code; regex detectors cannot verify semantic preservation, so run your own evals after trimming.

## Run Tests
```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
python3 examples/trimmed-agent-stack/hooks/validate_output.py --self-test
```

## License
MIT. See [`LICENSE`](LICENSE).
