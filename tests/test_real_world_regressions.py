"""Regression tests derived from real-world repo stress tests & EGM review."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agent_barber.analyzer import analyze
from agent_barber.reporter import render_comparison_markdown, render_json, render_markdown
from agent_barber.economics import simulate_session
from agent_barber.scanner import parse_trace, scan_paths


class TestRealWorldRegressions(unittest.TestCase):
    def test_ignores_react_and_nested_mod_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "AGENTS.md").write_text("# Agents\nKeep builds green.\n", encoding="utf-8")
            (t / "hooks").mkdir()
            (t / "hooks" / "validate.py").write_text("print('ok')\n", encoding="utf-8")
            (t / "src" / "hooks").mkdir(parents=True)
            (t / "src" / "hooks" / "useAuth.ts").write_text("export const useAuth = () => null;\n", encoding="utf-8")
            (t / "mods" / "easel" / "hooks" / "core").mkdir(parents=True)
            (t / "mods" / "easel" / "hooks" / "core" / "cal.ts").write_text("export const x = 1;\n", encoding="utf-8")
            (t / ".claude" / "hooks").mkdir(parents=True)
            (t / ".claude" / "hooks" / "pre_tool.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")

            arts, mode = scan_paths([t])
            res = analyze(arts, [str(t)], mode, harness="claude-code")
            self.assertEqual(res.hooks_found, 2)

    def test_discovers_github_copilot_instructions_and_harness_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / ".github").mkdir()
            (t / ".github" / "copilot-instructions.md").write_text("Use uv.\n", encoding="utf-8")
            (t / ".github" / "instructions").mkdir()
            (t / ".github" / "instructions" / "api.instructions.md").write_text("API rules.\n", encoding="utf-8")
            (t / "CLAUDE.local.md").write_text("# Local notes\n", encoding="utf-8")
            (t / ".clinerules").write_text("Use pytest.\n", encoding="utf-8")
            (t / ".windsurfrules").write_text("Be brief.\n", encoding="utf-8")
            (t / ".cursor" / "rules").mkdir(parents=True)
            (t / ".cursor" / "rules" / "style.mdc").write_text("---\ndescription: style\n---\nBody\n", encoding="utf-8")
            # Plain docs/rules/overview.md without frontmatter should NOT be treated as a skill.
            (t / "docs" / "rules").mkdir(parents=True)
            (t / "docs" / "rules" / "overview.md").write_text("# Business rules\nNot an agent skill.\n", encoding="utf-8")

            arts, _ = scan_paths([t])
            kinds = {a.rel_path: a.kind for a in arts}
            self.assertEqual(kinds.get(".github/copilot-instructions.md"), "instruction")
            self.assertEqual(kinds.get(".github/instructions/api.instructions.md"), "skill")
            self.assertEqual(kinds.get("CLAUDE.local.md"), "instruction")
            self.assertEqual(kinds.get(".clinerules"), "instruction")
            self.assertEqual(kinds.get(".windsurfrules"), "instruction")
            self.assertEqual(kinds.get(".cursor/rules/style.mdc"), "skill")
            self.assertNotIn("docs/rules/overview.md", kinds)

    def test_symlink_escape_blocked_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as outer, tempfile.TemporaryDirectory() as repo:
            secret = Path(outer) / "secret.md"
            secret.write_text("TOP_SECRET_VALUE=12345\n", encoding="utf-8")
            ext_skill = Path(outer) / "linked-skill"
            ext_skill.mkdir()
            (ext_skill / "SKILL.md").write_text("---\nname: linked-skill\n---\nHello\n", encoding="utf-8")

            link_file = Path(repo) / "CLAUDE.md"
            link_file.symlink_to(secret)
            link_dir = Path(repo) / "linked-skill"
            link_dir.symlink_to(ext_skill)
            cycle_dir = Path(repo) / "loop"
            cycle_dir.symlink_to(repo)

            stats_default: dict[str, int] = {}
            arts_default, mode = scan_paths([Path(repo)], stats=stats_default)
            self.assertEqual(arts_default, [])
            self.assertGreaterEqual(stats_default.get("skipped_symlinks", 0), 2)

            empty_res = analyze(
                arts_default,
                [repo],
                mode,
                extra_notes=[
                    f"Skipped {stats_default['skipped_symlinks']} symlink(s) (symlinks are disabled by default). Re-run with --follow-symlinks or audit the symlink target directory directly."
                ],
            )
            econ = simulate_session(0, 0)
            md = render_markdown(empty_res, econ)
            self.assertIn("--follow-symlinks", md)

            # Explicit --follow-symlinks follows linked skill dirs and avoids symlink cycles.
            arts_follow, _ = scan_paths([Path(repo)], follow_symlinks=True)
            rels = {a.rel_path for a in arts_follow}
            self.assertIn("CLAUDE.md", rels)
            self.assertIn("linked-skill/SKILL.md", rels)

    def test_negation_and_linter_invocation_not_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "AGENTS.md").write_text(
                "# Rules\n"
                "- Never skip tests.\n"
                "- Do not use npm; always use pnpm.\n"
                "- Avoid pip, use uv.\n"
                "- Be concise.\n"
                "- Write comprehensive tests.\n"
                "- Always run ruff and prettier before committing.\n",
                encoding="utf-8",
            )
            arts, mode = scan_paths([t])
            res = analyze(arts, [str(t)], mode, harness="claude-code")
            self.assertFalse(any(i.id.startswith("CLASH-") for i in res.issues), res.issues)
            self.assertFalse(any(i.id.startswith("REASGN-") for i in res.issues), res.issues)

    def test_cache_buster_does_not_match_expiry_prose_or_lazy_skill_body(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "AGENTS.md").write_text(
                "Trust a fetched file only while the current date is before its expiry timestamp.\n"
                "```yaml\ncurrent timestamp: {{timestamp}}\n```\n",
                encoding="utf-8",
            )
            (t / "skills" / "workflow").mkdir(parents=True)
            (t / "skills" / "workflow" / "SKILL.md").write_text(
                "---\nname: workflow\n---\nArchive to `.archive/report-{{timestamp}}.json`.\n",
                encoding="utf-8",
            )
            arts, mode = scan_paths([t])
            res = analyze(arts, [str(t)], mode, harness="claude-code")
            self.assertFalse(any(i.id.startswith("CACHE-") for i in res.issues), res.issues)

    def test_parallel_inline_code_templates_not_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "skills" / "docx").mkdir(parents=True)
            (t / "skills" / "pptx").mkdir(parents=True)
            (t / "skills" / "docx" / "SKILL.md").write_text(
                "---\nname: docx\n---\n\n"
                "`docx` is preinstalled — do not run `npm install` first; write the script and `require('docx')` directly when building documents in this workspace reliably.\n",
                encoding="utf-8",
            )
            (t / "skills" / "pptx" / "SKILL.md").write_text(
                "---\nname: pptx\n---\n\n"
                "`pptxgenjs` is preinstalled — do not run `npm install` first; write the script and `require('pptxgenjs')` directly when building decks in this workspace reliably.\n",
                encoding="utf-8",
            )
            arts, mode = scan_paths([t])
            res = analyze(arts, [str(t)], mode, harness="claude-code")
            self.assertFalse(any(i.id.startswith("DUP-") for i in res.issues), res.issues)

    def test_deduplicated_savings_never_exceed_mcp_pool(self) -> None:
        bloated = ROOT / "examples" / "bloated-agent-stack"
        trace = parse_trace(bloated / "sample_trace.jsonl")
        arts, mode = scan_paths([bloated])
        res = analyze(arts, [str(bloated)], mode, trace=trace, harness="claude-code")
        self.assertLessEqual(res.estimated_eager_tokens_reducible, res.eager_tokens)

    def test_nonexistent_path_exits_2_and_empty_dir_fails_gate(self) -> None:
        env = {"PYTHONPATH": str(SRC), "PATH": "/usr/bin:/bin"}
        p_missing = subprocess.run(
            [sys.executable, "-m", "agent_barber", "audit", "/does/not/exist/anywhere"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
        )
        self.assertEqual(p_missing.returncode, 2)

        with tempfile.TemporaryDirectory() as tmp:
            p_empty = subprocess.run(
                [sys.executable, "-m", "agent_barber", "audit", tmp, "--fail-below", "80"],
                cwd=str(ROOT), env=env, capture_output=True, text=True,
            )
            self.assertEqual(p_empty.returncode, 1)
            self.assertIn("N/A", p_empty.stdout)

    def test_markdown_escaping_prevents_html_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "AGENTS.md").write_text(
                "Current timestamp is {{timestamp}} <script>alert(1)</script>\n",
                encoding="utf-8",
            )
            arts, mode = scan_paths([t])
            res = analyze(arts, [str(t)], mode, harness="claude-code")
            econ = simulate_session(res.eager_tokens, res.eager_tokens)
            md = render_markdown(res, econ)
            self.assertNotIn("<script>", md)
            self.assertIn("&lt;script&gt;", md)

    def test_compare_negative_score_delta_formatted_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as bdir, tempfile.TemporaryDirectory() as adir:
            (Path(bdir) / "AGENTS.md").write_text("# Clean\nShort rule.\n", encoding="utf-8")
            (Path(adir) / "AGENTS.md").write_text(
                "Current timestamp is {{timestamp}}\n- Always run tests.\n- Skip tests.\n",
                encoding="utf-8",
            )
            ba, bm = scan_paths([Path(bdir)])
            aa, am = scan_paths([Path(adir)])
            br = analyze(ba, [bdir], bm)
            ar = analyze(aa, [adir], am)
            econ = simulate_session(br.eager_tokens, ar.eager_tokens)
            md = render_comparison_markdown(br, ar, econ, after_trace_provided=False)
            self.assertNotIn("+-", md)
            self.assertGreater(econ.design_time_delta_pct, 0.0)

    def test_triz_labels_separate_harm_elimination_and_segmentation(self) -> None:
        bloated = ROOT / "examples" / "bloated-agent-stack"
        arts, mode = scan_paths([bloated])
        res = analyze(arts, [str(bloated)], mode, harness="claude-code")
        by_prefix = {i.id.split("-")[0]: i.tr_task for i in res.issues}
        self.assertEqual(by_prefix["CLASH"], "Harm Elimination (Contradiction / Separation)")
        self.assertEqual(by_prefix["CACHE"], "Harm Elimination (Contradiction / Separation)")
        skill_bloat = [i for i in res.issues if i.id.startswith("BLOAT-") and i.cache_impact == "on_demand"]
        self.assertTrue(skill_bloat)
        for iss in skill_bloat:
            self.assertEqual(iss.tr_task, "Segmentation / Lazy Loading")

    def test_library_score_smoothly_improves_on_partial_cleanup(self) -> None:
        shared_para = (
            "Always follow the organization deployment checklist carefully across staging "
            "and production clusters before promoting any container image tag to live traffic."
        )
        with tempfile.TemporaryDirectory() as bdir, tempfile.TemporaryDirectory() as adir:
            for base, count in ((Path(bdir), 8), (Path(adir), 4)):
                for i in range(count):
                    d = base / "skills" / f"pack-{i:02d}"
                    d.mkdir(parents=True)
                    filler = " ".join(f"domainword{i}_{k}" for k in range(1800))
                    (d / "SKILL.md").write_text(
                        f"---\nname: pack-{i:02d}\n---\n\n{shared_para}\n\n{filler}\n",
                        encoding="utf-8",
                    )
            ba, bm = scan_paths([Path(bdir)])
            aa, am = scan_paths([Path(adir)])
            br = analyze(ba, [bdir], bm, harness="claude-code")
            ar = analyze(aa, [adir], am, harness="claude-code")
            self.assertIsNotNone(br.library_score)
            self.assertIsNotNone(ar.library_score)
            self.assertGreater(ar.library_score or 0, br.library_score or 0)
            econ = simulate_session(br.eager_tokens, ar.eager_tokens)
            cmp_md = render_comparison_markdown(br, ar, econ)
            expected_delta = (ar.library_score or 0) - (br.library_score or 0)
            self.assertIn(f"**+{expected_delta}**", cmp_md)

    def test_disambiguates_duplicate_instructions_and_skill_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            for folder in ("alpha-flow", "beta-flow"):
                d = t / ".agent" / "skills" / folder
                d.mkdir(parents=True)
                (d / "instructions.md").write_text(
                    f"---\nname: {folder}\n---\nInstructions for {folder}.\n",
                    encoding="utf-8",
                )
            arts, mode = scan_paths([t])
            res = analyze(arts, [str(t)], mode, harness="claude-code")
            names = {item.name for item in res.inventory}
            self.assertIn("skill:alpha-flow/instructions", names)
            self.assertIn("skill:beta-flow/instructions", names)
            self.assertNotIn("skill:instructions", names)

    def test_large_inventory_compacts_markdown_and_shows_eager_breakdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "AGENTS.md").write_text("# Agents\nKeep builds green.\n", encoding="utf-8")
            for i in range(15):
                d = t / "skills" / f"bmad-item-{i:02d}"
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(
                    f"---\nname: bmad-item-{i:02d}\ndescription: Helper {i}\n---\nBody {i}\n",
                    encoding="utf-8",
                )
            for i in range(10):
                d = t / "skills" / f"gds-item-{i:02d}"
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(
                    f"---\nname: gds-item-{i:02d}\ndescription: Game helper {i}\n---\nBody {i}\n",
                    encoding="utf-8",
                )
            arts, mode = scan_paths([t])
            res = analyze(arts, [str(t)], mode, harness="claude-code")
            econ = simulate_session(res.eager_tokens, res.eager_tokens)
            md = render_markdown(res, econ)
            self.assertIn("### Eager Prefix Breakdown", md)
            self.assertIn("`bmad-*`", md)
            self.assertIn("`gds-*`", md)
            self.assertIn("... +6 more items", md)
            data = json.loads(render_json(res, econ))
            self.assertEqual(len(data["audit"]["inventory"]), 26)


if __name__ == "__main__":
    unittest.main()
