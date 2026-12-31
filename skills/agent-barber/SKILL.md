---
name: agent-barber
description: "Audit and trim AI agent context stacks (AGENTS.md, CLAUDE.md, SKILL.md, .mcp.json, MCP tool schemas, and JSON/JSONL traces) using TRIZ-inspired trimming while preserving KV-cache prefixes. Read-only CLI reporting + guided manual remediation."
---

# Agent Barber

Apply **TRIZ Chapter 4 (Function Analysis and Functional Idealization / Trimming)** to an AI agent's context stack. Instead of dropping tokens at runtime and breaking prompt caches, remove harmful interactions and reassign functions at design time.

## 4-Step Workflow

### 1. Run the Baseline Audit
Run the CLI against the target repo or agent config directory (add `--trace` if you have a JSON/JSONL session trace; use `PYTHONPATH=src python3 -m agent_barber` when running from a checkout without installing):

```bash
agent-barber audit <path...> --harness claude-code [--trace session.jsonl] --model claude_sonnet --out reports/audit.md
```

This builds a full context inventory (grouping MCP tools by server, showing the top 20 items in Markdown and all items in JSON), flags rule clashes, KV-cache prefix busters, cross-file duplication, prose-enforced deterministic rules, generic scaffolding, oversized skill docs, and dead or oversized trace tools, and estimates KV-cache break-even economics.

### 2. Qualitative TRIZ Ch 04 Function Analysis
Before trimming any file, rule, or tool:
1. **Map Useful Functions first:** write each component's job as `noun + verb + object` before changing or removing it.
2. **Build the Functional Hierarchy:** order components by closeness to the final validated agent output (the supersystem deliverable). Target low-rank, high-cost components first.
3. **Separate Harm Elimination from Functional Trimming:**
   - **Harm Elimination (Contradiction / Separation):** fix `Harmful` interactions first (resolve `CLASH` contradictions and move dynamic `CACHE` prefix busters out of the static prefix).
   - **Functional Trimming (Tasks 1-3):** apply only to useful components while keeping every valid function intact.
- **Interaction Matrix:** check pairwise interactions across core components and the supersystem (LLM parametric knowledge, deterministic code/hooks/linters, JSON schemas, external filesystem/DB, user), tagging `Useful`, `Harmful`, `Excessive`, `Insufficient`, `Poorly Controlled`, or `Missing`.
- **Comparative Binary Ranking (`+1`, `0`, `-1`):** compare candidate problems pairwise and work on the top-ranked targets first.

### 3. Execute Harm Elimination, Trimming Tasks 1-3, and Segmentation
Verify every useful function is still covered before deleting anything:
- **Harm Elimination (Contradiction / Separation):**
  - Resolve conflicting directives (`CLASH`) and move dynamic timestamps or session IDs (`CACHE`) out of the static prefix into appended user/tool messages.
- **Task 1: Delete (Function Not Needed):**
  - Remove dead/zero-call MCP tools and copy-pasted instructions across `AGENTS.md` / `CLAUDE.md` (keep one canonical file and a 1-line pointer).
- **Task 2: Reassign (Shift Function to Another Component / Supersystem):**
  - Move deterministic formatting, JSON validity, linting, and naming checks out of prose into JSON Schemas, linters (`ruff`/`eslint`), or pre/post hooks (`hooks/`).
  - Mark niche MCP servers with `"defer_loading": true` (Tool Search) so the eager prefix stays small and cache-safe.
  - Offload oversized raw tool outputs (>=1,500 tokens) to files or summarize them before appending to conversation history.
- **Task 3: Self-Deliver (Let Target Object Handle It):**
  - Delete generic tutorials (`git basics`, PEP 8 lectures, "think step by step") and pasted ASCII directory trees the model already knows or can inspect on demand.
- **Segmentation / Lazy Loading (TRIZ Principles #1 Segmentation, #15 Dynamization, #25 Self-Service):**
  - Split oversized `SKILL.md` files (>1,500 tokens) into a slim index entrypoint plus on-demand reference files.

### 4. KV-Cache & Eval Verification Gate
1. Confirm the trimmed static prefix has no dynamic timestamps, UUIDs, or mid-loop edits.
2. Compare before vs. after:
   ```bash
   agent-barber compare <before_dir> <after_dir> --harness claude-code [--trace before.jsonl --after-trace after.jsonl] --out reports/compare.md
   ```
3. Run your agent's task eval suite (or smoke tests) to confirm zero accuracy regression before merging. Do not ship token cuts that drop eval pass rate.
