"""Markdown, comparison, and JSON report renderers (escaped for CI summaries)."""
from __future__ import annotations

import json
import re
from dataclasses import asdict
from typing import Dict, List, Optional

from .analyzer import AuditResult, InteractionIssue, InventoryItem
from .economics import EconomicsComparison

MAX_INVENTORY_ROWS = 20


def _esc(text: str) -> str:
    """Escape untrusted repository strings so reports cannot inject HTML or Markdown."""
    cleaned = re.sub(r"[\r\n]+", " ", str(text))
    cleaned = cleaned.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    cleaned = cleaned.replace("`", "'").replace("[", "\\[").replace("]", "\\]")
    cleaned = cleaned.replace("|", "\\|")
    return cleaned


def _fmt_score(score: Optional[int]) -> str:
    return "N/A" if score is None else f"{score} / 100"


def _skill_prefix(name: str) -> str:
    raw = name[6:] if name.startswith("skill:") else name
    parts = re.split(r"[-_/]", raw, maxsplit=1)
    if len(parts) < 2 or len(parts[0]) < 2:
        return ""
    return parts[0]


def _summarize_hidden_items(items: List[InventoryItem]) -> str:
    prefix_counts: Dict[str, int] = {}
    for item in items:
        if item.kind == "skill":
            p = _skill_prefix(item.name)
            if p:
                prefix_counts[p] = prefix_counts.get(p, 0) + 1
    repeated = sorted(
        ((p, c) for p, c in prefix_counts.items() if c >= 2),
        key=lambda kv: (-kv[1], kv[0]),
    )
    if not repeated:
        return "use `--format json` for full list"
    top = repeated[:3]
    parts = [f"{_esc(p)}-* ({c})" for p, c in top]
    shown = sum(c for _, c in top)
    other = len(items) - shown
    if other > 0:
        parts.append(f"other ({other})")
    return ", ".join(parts)


def _render_eager_breakdown(result: AuditResult) -> List[str]:
    if result.eager_tokens <= 0:
        return []
    total = result.eager_tokens
    inst_items = [i for i in result.inventory if i.kind == "instruction" and i.eager_tokens > 0]
    mcp_items = [i for i in result.inventory if i.kind == "mcp_server" and i.eager_tokens > 0]
    skill_items = [i for i in result.inventory if i.kind == "skill" and i.eager_tokens > 0]
    other_items = [
        i
        for i in result.inventory
        if i.kind not in {"instruction", "mcp_server", "skill"} and i.eager_tokens > 0
    ]

    lines: List[str] = ["### Eager Prefix Breakdown", ""]
    has_lazy_skill = any(i.mode == "On-demand (index eager)" for i in skill_items)
    skill_label = "Skill frontmatter indexes" if has_lazy_skill else "Skills (eager)"
    skill_tok = sum(i.eager_tokens for i in skill_items)

    def _pct(tok: int) -> str:
        return f"{(tok / total) * 100.0:.1f}%"

    if inst_items:
        t = sum(i.eager_tokens for i in inst_items)
        lines.append(f"- **Instructions:** {len(inst_items)} file(s), **{t:,} tok** ({_pct(t)})")
    if mcp_items:
        t = sum(i.eager_tokens for i in mcp_items)
        lines.append(f"- **Eager MCP schemas:** {len(mcp_items)} server(s), **{t:,} tok** ({_pct(t)})")
    if skill_items:
        lines.append(f"- **{skill_label}:** {len(skill_items)} skill(s), **{skill_tok:,} tok** ({_pct(skill_tok)})")
        if len(skill_items) >= 6:
            groups: Dict[str, List[int]] = {}
            for item in skill_items:
                p = _skill_prefix(item.name)
                if p:
                    bucket = groups.setdefault(p, [0, 0])
                    bucket[0] += 1
                    bucket[1] += item.eager_tokens
            repeated = sorted(
                ((p, c, tok) for p, (c, tok) in groups.items() if c >= 2),
                key=lambda x: (-x[2], -x[1], x[0]),
            )
            if repeated:
                top = repeated[:4]
                group_parts = [f"`{_esc(p)}-*` ({c} skills: {tok:,} tok)" for p, c, tok in top]
                used_count = sum(c for _, c, _ in top)
                used_tok = sum(tok for _, _, tok in top)
                if len(skill_items) > used_count:
                    group_parts.append(
                        f"other ({len(skill_items) - used_count} skills: {skill_tok - used_tok:,} tok)"
                    )
                lines.append(f"  - Top prefix groups: {', '.join(group_parts)}")
    if other_items:
        t = sum(i.eager_tokens for i in other_items)
        lines.append(f"- **Other configs:** {len(other_items)} item(s), **{t:,} tok** ({_pct(t)})")

    if (
        result.estimated_eager_tokens_reducible == 0
        and has_lazy_skill
        and len(skill_items) >= 10
        and (skill_tok / total) >= 0.50
    ):
        lines.append(
            f"- *Tip:* No single skill index failed lint, yet skill frontmatters drive {_pct(skill_tok)} of eager prefix tokens. Pruning unused skill packs cuts eager tokens directly."
        )
    lines.append("")
    return lines


def _group_by_task(issues: List[InteractionIssue]) -> Dict[str, List[InteractionIssue]]:
    groups: Dict[str, List[InteractionIssue]] = {
        "Harm Elimination (Contradiction / Separation)": [],
        "Task 1: Delete": [],
        "Task 2: Reassign": [],
        "Task 3: Self-Deliver": [],
        "Segmentation / Lazy Loading": [],
    }
    for issue in issues:
        groups.setdefault(issue.tr_task, []).append(issue)
    return groups


def render_markdown(result: AuditResult, econ: EconomicsComparison) -> str:
    targets_s = ", ".join(_esc(p) for p in result.target_paths)
    tok_label = (
        "tiktoken (cl100k_base)" if result.tokenizer_mode == "tiktoken" else "estimated"
    )
    lines: List[str] = [
        "# Agent Barber: Context Audit Report",
        "",
        f"> **Targets:** `{targets_s}` | **Harness:** `{result.harness}` | **Tokenizer:** `{tok_label}` | **Artifacts:** {result.raw_artifact_count}",
        "",
    ]

    if result.status == "no_artifacts":
        lines.extend(
            [
                "## Result: N/A (No Artifacts Found)",
                "",
                "No supported agent context files (`AGENTS.md`, `CLAUDE.md`, `SKILL.md`, `.mcp.json`, exported MCP JSON schemas) were found in the target path.",
                "",
            ]
        )
        if result.notes:
            lines.append("## Notes")
            lines.append("")
            for note in result.notes:
                lines.append(f"- {_esc(note)}")
            lines.append("")
        return "\n".join(lines)

    cost_delta = econ.design_time_10k_usd - econ.baseline_10k_usd
    cost_delta_s = f"-${abs(cost_delta):,.2f}" if cost_delta < 0 else f"+${cost_delta:,.2f}"
    lines.extend(
        [
            "## Executive Summary",
            "",
            "| Metric | Value |",
            "| :--- | :--- |",
            f"| **Prefix Hygiene Score** (gated by `--fail-below`) | **{_fmt_score(result.readiness_score)}** |",
            f"| **On-Demand Library Score** (lazy `SKILL.md` bodies) | {_fmt_score(result.library_score)} |",
            f"| **Eager Prefix Tokens** (sent every turn) | **{result.eager_tokens:,}** |",
            f"| **On-Demand Skill Tokens** (loaded when invoked) | {result.on_demand_skill_tokens:,} |",
            f"| **Deferred MCP Tokens** (`defer_loading: true`) | {result.deferred_tokens:,} |",
            f"| **MCP tools** (eager / deferred / disabled) | {result.eager_mcp_tools} / {result.deferred_mcp_tools} / {result.disabled_mcp_tools} |",
            f"| **Hooks detected** (`hooks/`) | {result.hooks_found} |",
            f"| **Total findings** | {len(result.issues)} ({sum(1 for i in result.issues if i.severity == 'high')} high) |",
            f"| **Est. eager tokens reducible** (deduplicated) | ~{result.estimated_eager_tokens_reducible:,} |",
            f"| **Est. input-token delta / 10k sessions** | **{cost_delta_s}** ({econ.design_time_delta_pct:+.1f}%) |",
            "",
            "*Scoring:* Prefix Hygiene starts at 100 and deducts only for eager/prefix issues (`Harmful` -12/-7, eager `BLOAT` -10/-5, eager `DUP` -8/-4, `Poorly Controlled` -6, `TRACE` -7, `SELF` -4, eager size >4k/-4 or >8k/-8; zero unverified bonuses). On-Demand Library uses smooth saturating category penalties (`BLOAT` up to -40, `DUP` up to -40, other up to -20).",
            "",
        ]
    )

    lines.extend(_render_eager_breakdown(result))

    if result.notes:
        lines.append("## Notes")
        lines.append("")
        for note in result.notes:
            lines.append(f"- {_esc(note)}")
        lines.append("")

    lines.extend(
        [
            "## Context Inventory",
            "",
            "| Item | Kind | Eager Tok | On-Demand Tok | Deferred Tok | Files | Mode |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :--- |",
        ]
    )
    shown_inventory = result.inventory[:MAX_INVENTORY_ROWS]
    hidden_inventory = result.inventory[MAX_INVENTORY_ROWS:]
    for item in shown_inventory:
        lines.append(
            f"| `{_esc(item.name)}` | {item.kind} | {item.eager_tokens:,} | {item.on_demand_tokens:,} | {item.deferred_tokens:,} | {item.artifacts_count} | {item.mode} |"
        )
    if hidden_inventory:
        rest_eager = sum(i.eager_tokens for i in hidden_inventory)
        rest_on_demand = sum(i.on_demand_tokens for i in hidden_inventory)
        rest_deferred = sum(i.deferred_tokens for i in hidden_inventory)
        rest_files = sum(i.artifacts_count for i in hidden_inventory)
        prefix_summary = _summarize_hidden_items(hidden_inventory)
        lines.append(
            f"| *... +{len(hidden_inventory)} more items ({prefix_summary})* | mixed | {rest_eager:,} | {rest_on_demand:,} | {rest_deferred:,} | {rest_files} | Use `--format json` for full list |"
        )

    lines.extend(
        [
            "",
            "## Findings (Grouped by Trimming Move)",
            "",
            "*Per-finding token estimates are upper bounds; overlapping findings are deduplicated in the summary above.*",
            "",
        ]
    )
    if not result.issues:
        lines.append("No structural trimming issues detected.")
    else:
        for task_name, task_issues in _group_by_task(result.issues).items():
            if not task_issues:
                continue
            lines.append(f"### {task_name} ({len(task_issues)})")
            lines.append("")
            for iss in task_issues:
                locs = ", ".join(f"`{_esc(l)}`" for l in iss.locations)
                lines.append(
                    f"- **[{iss.id}] {_esc(iss.title)}** (`{iss.severity}` | {iss.function_type} | est. -{iss.estimated_tokens_saved:,} tok | cache: `{iss.cache_impact}`)"
                )
                lines.append(f"  - Locations: {locs}")
                lines.append(f"  - Evidence: {_esc(iss.evidence)}")
                lines.append(f"  - Action: {_esc(iss.recommendation)}")
            lines.append("")

    if result.trace_summary is not None:
        ts = result.trace_summary
        t_fmt = getattr(ts, "trace_format", "generic")
        used_str = ", ".join(
            f"`{_esc(k)}`×{v}" for k, v in sorted(ts.used_tool_counts.items())
        ) or "none"
        lines.extend(
            [
                "## Trace Summary",
                "",
                f"- Trace file: `{_esc(ts.path)}` (format: `{t_fmt}`, {ts.turns} turns)",
                f"- Declared tools in trace: {len(ts.declared_tools)}",
                f"- Unique tools called: {len(ts.used_tool_counts)} ({used_str})",
                f"- Total tool output tokens: {ts.total_tool_output_tokens:,} ({len(ts.oversized_tool_outputs)} oversized >= 1,500 tok)",
            ]
        )
        t_in = getattr(ts, "total_input_tokens", 0)
        t_cache = getattr(ts, "total_cache_read_tokens", 0)
        t_out = getattr(ts, "total_output_tokens", 0)
        if t_in + t_cache > 0:
            hit_pct = (t_cache / (t_in + t_cache)) * 100.0
            lines.append(
                f"- Measured session telemetry: uncached input **{t_in:,}** | cache read **{t_cache:,}** | output **{t_out:,}** | KV-cache hit rate: **{hit_pct:.1f}%**"
            )
        lines.append("")

    lines.extend(
        [
            "## KV-Cache & Input-Token Economics",
            "",
            f"*Preset:* **{econ.model_label}** ({econ.source}; min cacheable prefix: **{econ.min_cache_tokens:,} tok**; {econ.turns} turns/session; +{econ.avg_turn_append_tokens:,} tok appended/turn). **Input tokens only** (output tokens excluded).  ",
            f"*Mid-loop prefix-mutation break-even:* **>{econ.break_even_turns_20pct:.1f} turns** (20% cut) or **>{econ.break_even_turns_50pct:.1f} turns** (50% cut), before compressor compute and TTFT.",
            "",
            "| Strategy | Prefix Tokens | Cost / Session | Cost / 10k Sessions | vs. Baseline |",
            "| :--- | :---: | :---: | :---: | :---: |",
            f"| Baseline (cached, untrimmed) | {econ.baseline_prefix_tokens:,} | ${econ.baseline_session_usd:.4f} | ${econ.baseline_10k_usd:,.2f} | 0.0% |",
            f"| Equal-cut mid-loop compression ({econ.naive_cut_ratio:.0%} @ midpoint) | {econ.baseline_prefix_tokens:,} -> cut | ${econ.naive_runtime_session_usd:.4f} | ${econ.naive_runtime_10k_usd:,.2f} | {econ.naive_delta_pct:+.1f}% |",
            f"| **Design-time trimmed (cache-safe)** | **{econ.trimmed_prefix_tokens:,}** | **${econ.design_time_session_usd:.4f}** | **${econ.design_time_10k_usd:,.2f}** | **{econ.design_time_delta_pct:+.1f}%** |",
            "",
        ]
    )
    return "\n".join(lines)


def render_comparison_markdown(
    before: AuditResult,
    after: AuditResult,
    econ: EconomicsComparison,
    after_trace_provided: bool = False,
) -> str:
    tok_delta = after.eager_tokens - before.eager_tokens
    tok_pct = ((tok_delta / before.eager_tokens) * 100.0) if before.eager_tokens else 0.0
    score_delta_s = (
        f"{after.readiness_score - before.readiness_score:+d}"
        if (before.readiness_score is not None and after.readiness_score is not None)
        else "N/A"
    )
    lib_delta_s = (
        f"**{after.library_score - before.library_score:+d}**"
        if (before.library_score is not None and after.library_score is not None)
        else "N/A"
    )
    cost_delta = econ.design_time_10k_usd - econ.baseline_10k_usd
    cost_delta_s = f"-${abs(cost_delta):,.2f}" if cost_delta < 0 else f"+${cost_delta:,.2f}"

    before_clashes = sum(1 for i in before.issues if i.id.startswith("CLASH-"))
    after_clashes = sum(1 for i in after.issues if i.id.startswith("CLASH-"))
    before_cache = sum(1 for i in before.issues if i.id.startswith("CACHE-"))
    after_cache = sum(1 for i in after.issues if i.id.startswith("CACHE-"))
    before_dup = sum(1 for i in before.issues if i.id.startswith("DUP-"))
    after_dup = sum(1 for i in after.issues if i.id.startswith("DUP-"))

    after_titles = {i.title for i in after.issues}
    resolved: List[InteractionIssue] = []
    not_reverified: List[InteractionIssue] = []
    for iss in before.issues:
        if iss.id.startswith("TRACE-") and not after_trace_provided:
            not_reverified.append(iss)
        elif iss.title not in after_titles:
            resolved.append(iss)

    lines: List[str] = [
        "# Agent Barber: Before vs. After Benchmark",
        "",
        f"> **Before:** `{', '.join(_esc(p) for p in before.target_paths)}`  ",
        f"> **After:** `{', '.join(_esc(p) for p in after.target_paths)}`  ",
        f"> **Harness:** `{before.harness}` | **Tokenizer:** `{before.tokenizer_mode}` | **After-trace provided:** `{after_trace_provided}`",
        "",
        "## Delta Summary",
        "",
        "| Metric | Before | After | Delta |",
        "| :--- | :---: | :---: | :---: |",
        f"| **Prefix Hygiene Score** | {_fmt_score(before.readiness_score)} | **{_fmt_score(after.readiness_score)}** | **{score_delta_s}** |",
        f"| **On-Demand Library Score** | {_fmt_score(before.library_score)} | {_fmt_score(after.library_score)} | {lib_delta_s} |",
        f"| **Eager Prefix Tokens** (always-on) | {before.eager_tokens:,} | **{after.eager_tokens:,}** | **{tok_delta:+,} ({tok_pct:+.1f}%)** |",
        f"| **On-Demand Skill Tokens** (lazy body) | {before.on_demand_skill_tokens:,} | {after.on_demand_skill_tokens:,} | {after.on_demand_skill_tokens - before.on_demand_skill_tokens:+,} |",
        f"| **Deferred MCP Tokens** (`defer_loading: true`) | {before.deferred_tokens:,} | {after.deferred_tokens:,} | {after.deferred_tokens - before.deferred_tokens:+,} |",
        f"| MCP tools (eager / deferred) | {before.eager_mcp_tools} / {before.deferred_mcp_tools} | {after.eager_mcp_tools} / {after.deferred_mcp_tools} | {after.eager_mcp_tools - before.eager_mcp_tools:+d} / {after.deferred_mcp_tools - before.deferred_mcp_tools:+d} |",
        f"| Hooks detected (`hooks/`) | {before.hooks_found} | {after.hooks_found} | {after.hooks_found - before.hooks_found:+d} |",
        f"| Context clashes (`Harmful`) | {before_clashes} | {after_clashes} | {after_clashes - before_clashes:+d} |",
        f"| KV-cache prefix busters (`Harmful`) | {before_cache} | {after_cache} | {after_cache - before_cache:+d} |",
        f"| Cross-file duplicates (`Excessive`) | {before_dup} | {after_dup} | {after_dup - before_dup:+d} |",
        f"| Total findings | {len(before.issues)} | {len(after.issues)} | {len(after.issues) - len(before.issues):+d} |",
        f"| **Input-token cost / 10k sessions** | ${econ.baseline_10k_usd:,.2f} | **${econ.design_time_10k_usd:,.2f}** | **{cost_delta_s} ({econ.design_time_delta_pct:+.1f}%)** |",
        "",
        "## Input-Token Economics Comparison",
        "",
        f"*Preset:* **{econ.model_label}** (min cacheable prefix: **{econ.min_cache_tokens:,} tok**; {econ.turns} turns/session; +{econ.avg_turn_append_tokens:,} tok appended/turn). **Input tokens only** (output tokens excluded).",
        "",
        "| Strategy | Cost / Session | Cost / 10k Sessions | vs. Baseline |",
        "| :--- | :---: | :---: | :---: |",
        f"| Baseline (untrimmed, cached) | ${econ.baseline_session_usd:.4f} | ${econ.baseline_10k_usd:,.2f} | 0.0% |",
        f"| Equal-cut mid-loop compression ({econ.naive_cut_ratio:.0%} @ midpoint) | ${econ.naive_runtime_session_usd:.4f} | ${econ.naive_runtime_10k_usd:,.2f} | {econ.naive_delta_pct:+.1f}% |",
        f"| **Design-time trimmed (cache-safe)** | **${econ.design_time_session_usd:.4f}** | **${econ.design_time_10k_usd:,.2f}** | **{econ.design_time_delta_pct:+.1f}%** |",
        "",
        f"*Mid-loop prefix-mutation break-even:* **>{econ.break_even_turns_20pct:.1f} turns** (20% cut) or **>{econ.break_even_turns_50pct:.1f} turns** (50% cut), before compressor compute and TTFT.",
        "",
        "## Findings Resolved (Static)",
        "",
    ]

    if not resolved:
        lines.append("None.")
    else:
        for iss in resolved:
            lines.append(
                f"- **[{iss.id}]** ({iss.tr_task} | {iss.function_type}) {_esc(iss.title)} (est. -{iss.estimated_tokens_saved:,} tok)"
            )

    if not_reverified:
        lines.extend(["", "## Not Re-Verified (No `--after-trace` Provided)", ""])
        for iss in not_reverified:
            lines.append(
                f"- **[{iss.id}]** ({iss.tr_task} | {iss.function_type}) {_esc(iss.title)} (supply `--after-trace` to verify resolution)"
            )

    lines.extend(["", "## Remaining / New Findings (After)", ""])
    if not after.issues:
        lines.append("None detected on the trimmed stack.")
    else:
        for iss in after.issues:
            lines.append(
                f"- **[{iss.id}]** ({iss.tr_task} | {iss.function_type}) {_esc(iss.title)}"
            )
    lines.append("")
    return "\n".join(lines)


def render_json(result: AuditResult, econ: EconomicsComparison) -> str:
    payload = {
        "audit": asdict(result),
        "economics": asdict(econ),
    }
    return json.dumps(payload, indent=2)
