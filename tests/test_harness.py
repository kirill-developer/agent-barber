"""Unit tests for --harness eager vs on-demand skill token accounting."""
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

from agent_barber.analyzer import HARNESS_MODES, LAZY_SKILL_HARNESSES, analyze
from agent_barber.economics import simulate_session
from agent_barber.reporter import render_comparison_markdown, render_json, render_markdown
from agent_barber.scanner import Artifact, TraceSummary, scan_paths

BLOATED_DIR = ROOT / "examples" / "bloated-agent-stack"
TRIMMED_DIR = ROOT / "examples" / "trimmed-agent-stack"


class TestHarnessAccounting(unittest.TestCase):
    def test_generic_vs_lazy_on_bloated_stack(self) -> None:
        arts, mode = scan_paths([BLOATED_DIR])
        gen = analyze(arts, [str(BLOATED_DIR)], mode, harness="generic")
        self.assertEqual(gen.on_demand_skill_tokens, 0)
        self.assertEqual(gen.total_tokens, gen.eager_tokens + gen.deferred_tokens)

        for harness in sorted(LAZY_SKILL_HARNESSES):
            lazy = analyze(arts, [str(BLOATED_DIR)], mode, harness=harness)
            self.assertEqual(lazy.harness, harness)
            self.assertGreater(lazy.on_demand_skill_tokens, 0)
            self.assertLess(lazy.eager_tokens, gen.eager_tokens)
            self.assertEqual(
                lazy.total_tokens,
                lazy.eager_tokens + lazy.on_demand_skill_tokens + lazy.deferred_tokens,
            )
            self.assertIsNotNone(lazy.library_score)

    def test_frontmatter_tokens_metadata_and_fallbacks(self) -> None:
        art_meta = Artifact(
            path=Path("skills/a/SKILL.md"),
            rel_path="skills/a/SKILL.md",
            kind="skill",
            content="---\nname: a\n---\n" + ("body " * 400),
            tokens=500,
            lines=10,
            metadata={"skill_name": "a", "frontmatter_tokens": 0},
        )
        res = analyze([art_meta], ["."], "estimated", harness="claude-code")
        self.assertEqual(res.eager_tokens, 0)
        self.assertEqual(res.on_demand_skill_tokens, 500)

    def test_all_skill_findings_tagged_on_demand_in_lazy_harness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            shared = (
                "Always review every configuration change thoroughly across all staging environments "
                "and verify backup checksums and rollback procedures carefully before proceeding forward.\n"
            )
            for name in ("s1", "s2"):
                d = t / "skills" / name
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(
                    f"---\nname: {name}\n---\n\n{shared}\n\n"
                    + "You must strictly output valid JSON with no trailing commas.\n"
                    + "Always write clean and readable code and think step by step.\n"
                    + ("extra domain note " * 400),
                    encoding="utf-8",
                )
            arts, mode = scan_paths([t])
            res = analyze(arts, [str(t)], mode, harness="claude-code")
            self.assertGreater(len(res.issues), 0)
            for iss in res.issues:
                self.assertEqual(iss.cache_impact, "on_demand", f"Leaked non-on_demand: {iss}")
            # Prefix Hygiene Score remains 100 because no eager/instruction issues exist!
            self.assertEqual(res.readiness_score, 100)
            self.assertLess(res.library_score or 100, 100)

    def test_invalid_harness_rejected(self) -> None:
        with self.assertRaises(ValueError):
            analyze([], ["."], "estimated", harness="unknown")


class TestHarnessReportsAndCLI(unittest.TestCase):
    def test_harness_modes_tuple(self) -> None:
        self.assertIn("claude-code", HARNESS_MODES)
        self.assertIn("generic", HARNESS_MODES)

    def test_reports_include_scores_and_trace_format(self) -> None:
        arts, mode = scan_paths([BLOATED_DIR])
        ts = TraceSummary(
            path="trace.json",
            turns=4,
            declared_tools=[],
            used_tool_counts={},
            oversized_tool_outputs=[],
            total_tool_output_tokens=0,
            trace_format="otel_langfuse",
        )
        res = analyze(arts, [str(BLOATED_DIR)], mode, trace=ts, harness="antigravity")
        econ = simulate_session(res.eager_tokens, max(0, res.eager_tokens - 1000))
        md = render_markdown(res, econ)
        self.assertIn("Prefix Hygiene Score", md)
        self.assertIn("On-Demand Library Score", md)
        self.assertIn("otel_langfuse", md)
        self.assertIn("Input tokens only", md)
        self.assertNotIn("```mermaid", md)

        cmp_md = render_comparison_markdown(res, res, econ, after_trace_provided=False)
        self.assertIn("Not Re-Verified", cmp_md)

        data = json.loads(render_json(res, econ))
        self.assertEqual(data["audit"]["harness"], "antigravity")

    def test_cli_harness_audit_and_compare(self) -> None:
        env = {"PYTHONPATH": str(SRC), "PATH": "/usr/bin:/bin"}
        p_default = subprocess.run(
            [sys.executable, "-m", "agent_barber", "audit", str(BLOATED_DIR), "--format", "json"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
        )
        self.assertEqual(p_default.returncode, 0)
        d_def = json.loads(p_default.stdout)["audit"]
        self.assertEqual(d_def["harness"], "claude-code")
        self.assertGreater(d_def["on_demand_skill_tokens"], 0)

        p_cmp = subprocess.run(
            [sys.executable, "-m", "agent_barber", "compare", str(BLOATED_DIR), str(TRIMMED_DIR)],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
        )
        self.assertEqual(p_cmp.returncode, 0)
        self.assertIn("Prefix Hygiene Score", p_cmp.stdout)

        p_bad = subprocess.run(
            [sys.executable, "-m", "agent_barber", "audit", str(BLOATED_DIR), "--harness", "bogus"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
        )
        self.assertEqual(p_bad.returncode, 2)


if __name__ == "__main__":
    unittest.main()
