# Agent Barber: Before vs. After Benchmark

> **Before:** `examples/bloated-agent-stack`  
> **After:** `examples/trimmed-agent-stack`  
> **Harness:** `claude-code` | **Tokenizer:** `estimated` | **After-trace provided:** `False`

## Delta Summary

| Metric | Before | After | Delta |
| :--- | :---: | :---: | :---: |
| **Prefix Hygiene Score** | 0 / 100 | **100 / 100** | **+100** |
| **On-Demand Library Score** | 88 / 100 | 100 / 100 | **+12** |
| **Eager Prefix Tokens** (always-on) | 10,430 | **742** | **-9,688 (-92.9%)** |
| **On-Demand Skill Tokens** (lazy body) | 4,118 | 141 | -3,977 |
| **Deferred MCP Tokens** (`defer_loading: true`) | 0 | 1,429 | +1,429 |
| MCP tools (eager / deferred) | 22 / 0 | 4 / 18 | -18 / +18 |
| Hooks detected (`hooks/`) | 0 | 1 | +1 |
| Context clashes (`Harmful`) | 6 | 0 | -6 |
| KV-cache prefix busters (`Harmful`) | 5 | 0 | -5 |
| Cross-file duplicates (`Excessive`) | 2 | 0 | -2 |
| Total findings | 22 | 0 | -22 |
| **Input-token cost / 10k sessions** | $2,681.84 | **$1,495.71** | **-$1,186.12 (-44.2%)** |

## Input-Token Economics Comparison

*Preset:* **Claude Sonnet (90% cache-read discount, 5m TTL)** (min cacheable prefix: **1,024 tok**; 30 turns/session; +600 tok appended/turn). **Input tokens only** (output tokens excluded).

| Strategy | Cost / Session | Cost / 10k Sessions | vs. Baseline |
| :--- | :---: | :---: | :---: |
| Baseline (untrimmed, cached) | $0.2682 | $2,681.84 | 0.0% |
| Equal-cut mid-loop compression (90% @ midpoint) | $0.2024 | $2,023.73 | -24.5% |
| **Design-time trimmed (cache-safe)** | **$0.1496** | **$1,495.71** | **-44.2%** |

*Mid-loop prefix-mutation break-even:* **>46.0 turns** (20% cut) or **>11.5 turns** (50% cut), before compressor compute and TTFT.

## Findings Resolved (Static)

- **[BLOAT-03]** (Task 2: Reassign | Excessive) Eager MCP schema bloat (22 tools, 8,814 tok) (est. -7,051 tok)
- **[DUP-02]** (Task 1: Delete | Excessive) Cross-file duplication: skills/code-review/SKILL.md &lt;-&gt; skills/deploy-guide/SKILL.md (est. -1,887 tok)
- **[DUP-01]** (Task 1: Delete | Excessive) Cross-file duplication: AGENTS.md &lt;-&gt; CLAUDE.md (est. -368 tok)
- **[BLOAT-01]** (Segmentation / Lazy Loading | Excessive) Oversized skill doc: code-review (2,091 tok) (est. -1,254 tok)
- **[BLOAT-02]** (Segmentation / Lazy Loading | Excessive) Oversized skill doc: deploy-guide (2,064 tok) (est. -1,238 tok)
- **[CLASH-03]** (Harm Elimination (Contradiction / Separation) | Harmful) Context clash: Verbosity conflict (concise vs exhaustive) (est. -22 tok)
- **[CLASH-04]** (Harm Elimination (Contradiction / Separation) | Harmful) Context clash: Autonomy conflict (proceed autonomously vs always confirm) (est. -22 tok)
- **[CLASH-01]** (Harm Elimination (Contradiction / Separation) | Harmful) Context clash: Package manager conflict (uv vs pip/poetry) (est. -20 tok)
- **[CLASH-05]** (Harm Elimination (Contradiction / Separation) | Harmful) Context clash: Testing conflict (always run tests vs skip tests) (est. -20 tok)
- **[CACHE-02]** (Harm Elimination (Contradiction / Separation) | Harmful) KV-cache prefix buster: Dynamic prefix instruction (est. -19 tok)
- **[CLASH-02]** (Harm Elimination (Contradiction / Separation) | Harmful) Context clash: JS package manager conflict (pnpm vs npm/yarn) (est. -17 tok)
- **[CLASH-06]** (Harm Elimination (Contradiction / Separation) | Harmful) Direct directive contradiction: always vs never "format commit messages carefully" (est. -12 tok)
- **[CACHE-01]** (Harm Elimination (Contradiction / Separation) | Harmful) KV-cache prefix buster: Dynamic timestamp/date placeholder (est. -11 tok)
- **[CACHE-03]** (Harm Elimination (Contradiction / Separation) | Harmful) KV-cache prefix buster: Inline current time/date directive (est. -11 tok)
- **[CACHE-04]** (Harm Elimination (Contradiction / Separation) | Harmful) KV-cache prefix buster: Dynamic timestamp/date placeholder (est. -9 tok)
- **[CACHE-05]** (Harm Elimination (Contradiction / Separation) | Harmful) KV-cache prefix buster: Inline current time/date directive (est. -9 tok)
- **[SELF-01]** (Task 3: Self-Deliver | Excessive) Generic scaffolding the model already knows in AGENTS.md (est. -213 tok)
- **[REASGN-01]** (Task 2: Reassign | Poorly Controlled) Prose-enforced deterministic rules in AGENTS.md (est. -66 tok)
- **[REASGN-02]** (Task 2: Reassign | Poorly Controlled) Prose-enforced deterministic rules in CLAUDE.md (est. -39 tok)
- **[SELF-02]** (Task 3: Self-Deliver | Excessive) Generic scaffolding the model already knows in CLAUDE.md (est. -116 tok)

## Not Re-Verified (No `--after-trace` Provided)

- **[TRACE-02]** (Task 2: Reassign | Excessive) Oversized raw tool outputs in trace (3 payloads, 11,517 tok) (supply `--after-trace` to verify resolution)
- **[TRACE-01]** (Task 1: Delete | Excessive) Unused eager MCP tools in trace (17/22 never called) (supply `--after-trace` to verify resolution)

## Remaining / New Findings (After)

None detected on the trimmed stack.
