"""Core unit tests for agent-barber."""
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
from agent_barber.economics import cache_break_even_turns, simulate_session
from agent_barber.scanner import parse_trace, scan_paths
from agent_barber.tokens import count_tokens

BLOATED_DIR = ROOT / "examples" / "bloated-agent-stack"
TRIMMED_DIR = ROOT / "examples" / "trimmed-agent-stack"
TRACE_FILE = BLOATED_DIR / "sample_trace.jsonl"


class TestTokens(unittest.TestCase):
    def test_deterministic_nonzero(self) -> None:
        t1, mode1 = count_tokens("Hello world, this is an agent-barber test!")
        t2, mode2 = count_tokens("Hello world, this is an agent-barber test!")
        self.assertEqual(t1, t2)
        self.assertEqual(mode1, mode2)
        self.assertGreater(t1, 5)
        self.assertEqual(count_tokens("")[0], 0)


class TestEconomics(unittest.TestCase):
    def test_break_even_algebra(self) -> None:
        self.assertAlmostEqual(cache_break_even_turns(0.50, 1.25, 0.10), 11.5, places=4)
        self.assertAlmostEqual(cache_break_even_turns(0.50, 1.25, 0.05), 24.0, places=4)
        self.assertAlmostEqual(cache_break_even_turns(0.20, 1.25, 0.10), 46.0, places=4)

    def test_design_time_beats_equal_cut_mid_loop(self) -> None:
        econ = simulate_session(
            prefix_tokens=50_000,
            trimmed_prefix_tokens=25_000,
            turns=30,
            model_key="claude_sonnet",
        )
        self.assertLess(econ.design_time_session_usd, econ.baseline_session_usd)
        self.assertLess(econ.design_time_session_usd, econ.naive_runtime_session_usd)
        self.assertLess(econ.design_time_delta_pct, 0.0)
        self.assertAlmostEqual(econ.naive_cut_ratio, 0.50, places=4)

    def test_min_cache_tokens_respected(self) -> None:
        # 500 tok prefix with 0 appends never reaches 1,024 min_cache_tokens -> 1.0x every turn
        econ = simulate_session(
            prefix_tokens=500,
            trimmed_prefix_tokens=250,
            turns=5,
            avg_turn_append_tokens=0,
            model_key="claude_sonnet",
        )
        expected = 500 * 5 * (3.00 / 1_000_000.0)
        self.assertAlmostEqual(econ.baseline_session_usd, expected, places=9)

    def test_regression_not_clamped(self) -> None:
        econ = simulate_session(
            prefix_tokens=2_000,
            trimmed_prefix_tokens=4_000,
            turns=10,
            model_key="claude_sonnet",
        )
        self.assertGreater(econ.design_time_delta_pct, 0.0)
        self.assertGreater(econ.design_time_session_usd, econ.baseline_session_usd)

    def test_invalid_inputs_rejected(self) -> None:
        with self.assertRaises(ValueError):
            simulate_session(1000, 500, model_key="nonexistent_model")
        with self.assertRaises(ValueError):
            simulate_session(1000, 500, turns=0)


class TestScannerAndAnalyzer(unittest.TestCase):
    def test_bloated_stack_detectors(self) -> None:
        arts, mode = scan_paths([BLOATED_DIR])
        trace = parse_trace(TRACE_FILE)
        res = analyze(arts, [str(BLOATED_DIR)], mode, trace=trace, harness="claude-code")

        self.assertEqual(res.status, "ok")
        self.assertGreater(res.eager_mcp_tools, 15)
        self.assertGreaterEqual(len(trace.oversized_tool_outputs), 3)
        self.assertLessEqual(res.estimated_eager_tokens_reducible, res.eager_tokens)

        ids = [i.id for i in res.issues]
        self.assertTrue(any(i.startswith("CLASH-") for i in ids), f"Missing clash: {ids}")
        self.assertTrue(any(i.startswith("CACHE-") for i in ids), f"Missing cache buster: {ids}")
        self.assertTrue(any(i.startswith("DUP-") for i in ids), f"Missing dup: {ids}")
        self.assertTrue(any(i.startswith("BLOAT-") for i in ids), f"Missing bloat: {ids}")
        self.assertTrue(any(i.startswith("REASGN-") for i in ids), f"Missing reassign: {ids}")
        self.assertTrue(any(i.startswith("SELF-") for i in ids), f"Missing parametric: {ids}")
        self.assertTrue(any(i.startswith("TRACE-") for i in ids), f"Missing trace: {ids}")

    def test_trimmed_improves_over_bloated(self) -> None:
        b_arts, b_mode = scan_paths([BLOATED_DIR])
        a_arts, a_mode = scan_paths([TRIMMED_DIR])
        trace = parse_trace(TRACE_FILE)

        before = analyze(b_arts, [str(BLOATED_DIR)], b_mode, trace=trace, harness="claude-code")
        after = analyze(a_arts, [str(TRIMMED_DIR)], a_mode, trace=None, harness="claude-code")

        reduction = (before.eager_tokens - after.eager_tokens) / before.eager_tokens
        self.assertGreaterEqual(reduction, 0.60, f"Expected >=60% cut, got {reduction:.1%}")
        self.assertIsNotNone(before.readiness_score)
        self.assertIsNotNone(after.readiness_score)
        self.assertGreater(after.readiness_score or 0, before.readiness_score or 0)
        self.assertGreater(after.hooks_found, 0)
        self.assertGreater(after.deferred_mcp_tools, 0)
        self.assertFalse(any(i.id.startswith("CLASH-") for i in after.issues))
        self.assertFalse(any(i.id.startswith("CACHE-") for i in after.issues))

    def test_empty_dir_returns_no_artifacts_na(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            arts, mode = scan_paths([Path(tmp)])
            res = analyze(arts, [tmp], mode)
            self.assertEqual(res.status, "no_artifacts")
            self.assertIsNone(res.readiness_score)
            self.assertIsNone(res.library_score)

    def test_cli_audit_json_and_fail_below(self) -> None:
        env_cmd = [
            sys.executable, "-m", "agent_barber", "audit", str(BLOATED_DIR),
            "--trace", str(TRACE_FILE), "--format", "json", "--fail-below", "95",
        ]
        proc = subprocess.run(
            env_cmd,
            cwd=str(ROOT),
            env={"PYTHONPATH": str(SRC), "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertIn("audit", data)
        self.assertIn("economics", data)


if __name__ == "__main__":
    unittest.main()
