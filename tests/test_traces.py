"""Unit tests for multi-format trace parsing and skill frontmatter token counting."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agent_barber.analyzer import analyze
from agent_barber.scanner import TraceSummary, parse_trace, scan_paths
from agent_barber.tokens import count_tokens

GENERIC_TRACE = ROOT / "examples" / "bloated-agent-stack" / "sample_trace.jsonl"
CLAUDE_TRACE = ROOT / "examples" / "traces" / "claude_code_session.jsonl"
API_LOG_TRACE = ROOT / "examples" / "traces" / "api_log.json"
LANGFUSE_TRACE = ROOT / "examples" / "traces" / "langfuse_trace.json"
BLOATED_DIR = ROOT / "examples" / "bloated-agent-stack"


def _big_payload(label: str, count: int = 120) -> str:
    return "\n".join(
        f"{label} record {i:03d}: verbose diagnostic payload with status=ok shard={i % 4} details=alpha_beta_gamma"
        for i in range(count)
    )


class TestTraceFixtures(unittest.TestCase):
    def test_generic_fixture(self) -> None:
        summary = parse_trace(GENERIC_TRACE)
        self.assertIsInstance(summary, TraceSummary)
        self.assertEqual(summary.trace_format, "generic")
        self.assertGreater(summary.turns, 10)
        self.assertGreater(len(summary.declared_tools), 10)
        self.assertIn("git_status", summary.used_tool_counts)
        self.assertIn("jira_get_issue", summary.used_tool_counts)
        self.assertGreaterEqual(len(summary.oversized_tool_outputs), 3)
        self.assertGreater(summary.total_tool_output_tokens, 4500)

    def test_claude_code_fixture(self) -> None:
        summary = parse_trace(CLAUDE_TRACE)
        self.assertEqual(summary.trace_format, "claude_code")
        self.assertEqual(summary.turns, 6)
        self.assertEqual(summary.used_tool_counts, {"Grep": 1, "Bash": 1, "Read": 1})
        self.assertGreaterEqual(len(summary.oversized_tool_outputs), 1)
        self.assertEqual(summary.oversized_tool_outputs[0]["tool"], "Grep")
        self.assertGreaterEqual(summary.oversized_tool_outputs[0]["tokens"], 1500)
        self.assertGreater(summary.total_tool_output_tokens, summary.oversized_tool_outputs[0]["tokens"])

    def test_api_log_fixture(self) -> None:
        summary = parse_trace(API_LOG_TRACE)
        self.assertEqual(summary.trace_format, "api_log")
        self.assertGreaterEqual(summary.turns, 3)
        self.assertEqual(
            summary.declared_tools,
            sorted(
                [
                    "git_status",
                    "fetch_settlement_logs",
                    "jira_create_issue",
                    "slack_post_message",
                    "analytics_export_csv",
                ]
            ),
        )
        self.assertEqual(summary.used_tool_counts, {"git_status": 1, "fetch_settlement_logs": 1})
        self.assertEqual(len(summary.oversized_tool_outputs), 1)
        self.assertEqual(summary.oversized_tool_outputs[0]["tool"], "fetch_settlement_logs")
        self.assertGreaterEqual(summary.oversized_tool_outputs[0]["tokens"], 1500)

    def test_langfuse_fixture(self) -> None:
        summary = parse_trace(LANGFUSE_TRACE)
        self.assertEqual(summary.trace_format, "otel_langfuse")
        self.assertEqual(summary.turns, 2)
        self.assertEqual(
            summary.declared_tools,
            sorted(["git_diff", "jira_search_jql", "slack_list_channels"]),
        )
        # Root SPAN wraps children so it must NOT be counted as a tool call.
        self.assertEqual(summary.used_tool_counts, {"git_diff": 1, "jira_search_jql": 1})
        self.assertEqual(len(summary.oversized_tool_outputs), 1)
        self.assertEqual(summary.oversized_tool_outputs[0]["tool"], "jira_search_jql")
        self.assertGreaterEqual(summary.oversized_tool_outputs[0]["tokens"], 1500)

    def test_analyzer_integration_with_new_formats(self) -> None:
        arts, mode = scan_paths([BLOATED_DIR])
        for trace_path in (CLAUDE_TRACE, API_LOG_TRACE, LANGFUSE_TRACE):
            summary = parse_trace(trace_path)
            res = analyze(arts, [str(BLOATED_DIR)], mode, trace=summary)
            self.assertIsNotNone(res.trace_summary)
            self.assertEqual(res.trace_summary.trace_format, summary.trace_format)
            self.assertTrue(any(i.id.startswith("TRACE-") for i in res.issues))


class TestSyntheticTraceFormats(unittest.TestCase):
    def _write_and_parse(self, suffix: str, content: str) -> TraceSummary:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / f"trace{suffix}"
            p.write_text(content, encoding="utf-8")
            return parse_trace(p)

    def test_claude_code_unknown_tool_id_and_non_message_lines(self) -> None:
        big = _big_payload("cc")
        lines = [
            {"type": "file-history-snapshot", "files": ["a.py"]},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "tool_use", "id": "tu_1", "name": "SearchCode", "input": {"q": "x"}}],
                },
            },
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "tu_1", "content": [{"type": "text", "text": big}]},
                        {"type": "tool_result", "tool_use_id": "tu_missing", "content": "ok"},
                    ],
                },
            },
        ]
        summary = self._write_and_parse(".jsonl", "\n".join(json.dumps(x) for x in lines))
        self.assertEqual(summary.trace_format, "claude_code")
        self.assertEqual(summary.turns, 2)
        self.assertEqual(summary.used_tool_counts, {"SearchCode": 1})
        self.assertEqual(summary.oversized_tool_outputs[0]["tool"], "SearchCode")

    def test_anthropic_api_log_json(self) -> None:
        big = _big_payload("anthropic")
        doc = {
            "model": "claude-sonnet-4-5",
            "tools": [
                {"name": "db_query", "input_schema": {"type": "object"}},
                {"name": "unused_tool", "input_schema": {"type": "object"}},
            ],
            "messages": [
                {"role": "user", "content": "Run query"},
                {
                    "role": "assistant",
                    "content": [{"type": "tool_use", "id": "toolu_99", "name": "db_query", "input": {"sql": "SELECT 1"}}],
                },
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "toolu_99", "content": [{"type": "text", "text": big}]}],
                },
            ],
        }
        summary = self._write_and_parse(".json", json.dumps(doc))
        self.assertEqual(summary.trace_format, "api_log")
        self.assertEqual(summary.declared_tools, ["db_query", "unused_tool"])
        self.assertEqual(summary.used_tool_counts, {"db_query": 1})
        self.assertEqual(summary.oversized_tool_outputs[0]["tool"], "db_query")

    def test_openai_responses_api_input_output(self) -> None:
        big = _big_payload("responses")
        doc = {
            "tools": [{"name": "web_search"}, "unused_declared"],
            "input": [
                {"role": "user", "content": "Search docs"},
                {"type": "function_call", "call_id": "fc_1", "name": "web_search", "arguments": "{}"},
                {"type": "function_call_output", "call_id": "fc_1", "output": big},
            ],
            "output": [
                {"role": "assistant", "content": [{"type": "output_text", "text": "Done."}]},
            ],
        }
        summary = self._write_and_parse(".json", json.dumps(doc))
        self.assertEqual(summary.trace_format, "api_log")
        self.assertEqual(summary.declared_tools, ["unused_declared", "web_search"])
        self.assertEqual(summary.used_tool_counts, {"web_search": 1})
        self.assertEqual(summary.oversized_tool_outputs[0]["tool"], "web_search")

    def test_api_log_jsonl_multiple_requests_and_choices(self) -> None:
        big = _big_payload("jsonl_api")
        lines = [
            {
                "tools": [{"type": "function", "function": {"name": "list_files"}}],
                "messages": [{"role": "user", "content": "List files"}],
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "list_files"}}],
                        }
                    }
                ],
            },
            {
                "tools": [{"type": "function", "function": {"name": "read_log"}}],
                "messages": [
                    {"role": "tool", "tool_call_id": "c1", "content": "a.py\nb.py"},
                    {"role": "assistant", "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "read_log"}}]},
                    {"role": "tool", "tool_call_id": "c2", "content": big},
                ],
            },
        ]
        summary = self._write_and_parse(".jsonl", "\n".join(json.dumps(x) for x in lines))
        self.assertEqual(summary.trace_format, "api_log")
        self.assertEqual(summary.declared_tools, ["list_files", "read_log"])
        self.assertEqual(summary.used_tool_counts, {"list_files": 1, "read_log": 1})
        self.assertEqual(summary.oversized_tool_outputs[0]["tool"], "read_log")

    def test_otel_spans_list_attributes(self) -> None:
        big = _big_payload("otel")
        doc = {
            "spans": [
                {
                    "spanId": "root",
                    "type": "SPAN",
                    "name": "workflow",
                    "output": "final summary",
                },
                {
                    "spanId": "child_1",
                    "parentSpanId": "root",
                    "kind": "SPAN",
                    "name": "fetch-step",
                    "attributes": [
                        {"key": "gen_ai.tool.name", "value": {"stringValue": "fetch_docs"}},
                        {"key": "tool.output", "value": {"stringValue": big}},
                    ],
                },
                {
                    "spanId": "child_2",
                    "parentSpanId": "root",
                    "type": "SPAN",
                    "name": "leaf_sql_query",
                    "output": "row_count=42",
                },
                {
                    "spanId": "child_3",
                    "parentSpanId": "root",
                    "type": "TOOL",
                    "name": "ping",
                },
            ]
        }
        summary = self._write_and_parse(".json", json.dumps(doc))
        self.assertEqual(summary.trace_format, "otel_langfuse")
        # Generic non-TOOL SPAN without explicit tool_name is intentionally excluded.
        self.assertEqual(summary.used_tool_counts, {"fetch_docs": 1, "ping": 1})
        self.assertEqual(len(summary.oversized_tool_outputs), 1)
        self.assertEqual(summary.oversized_tool_outputs[0]["tool"], "fetch_docs")

    def test_antigravity_transcript_fixture(self) -> None:
        fixture = ROOT / "examples" / "traces" / "antigravity_transcript.jsonl"
        summary = parse_trace(fixture)
        self.assertEqual(summary.trace_format, "antigravity")
        self.assertEqual(summary.turns, 2)
        self.assertEqual(summary.used_tool_counts, {"read_file": 1, "run_command": 1})
        self.assertGreater(summary.total_tool_output_tokens, 200)
        self.assertEqual(summary.total_input_tokens, 15000)
        self.assertEqual(summary.total_cache_read_tokens, 12000)
        self.assertEqual(summary.total_output_tokens, 210)

    def test_empty_and_malformed_trace(self) -> None:
        empty = self._write_and_parse(".jsonl", "")
        self.assertEqual(empty.trace_format, "generic")
        self.assertEqual(empty.used_tool_counts, {})
        self.assertEqual(empty.total_tool_output_tokens, 0)

        malformed = self._write_and_parse(
            ".jsonl",
            "not json\n[1, 2, 3]\n" + json.dumps({"turn": 1, "role": "assistant", "event": "tool_call", "tool_name": "ok_tool"}),
        )
        self.assertEqual(malformed.trace_format, "generic")
        self.assertEqual(malformed.used_tool_counts, {"ok_tool": 1})


class TestSkillFrontmatterTokens(unittest.TestCase):
    def test_yaml_frontmatter_and_fallbacks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            fm = "---\nname: triage\ndescription: Triage incidents fast.\n---"
            s_yaml = root / "skills" / "triage" / "SKILL.md"
            s_yaml.parent.mkdir(parents=True)
            s_yaml.write_text(
                "\ufeff" + fm + "\n\n# Body\n" + ("Detailed step guidance.\n" * 20),
                encoding="utf-8",
            )

            s_plain = root / "skills" / "plain" / "SKILL.md"
            s_plain.parent.mkdir(parents=True)
            s_plain.write_text(
                "\n\n# Plain Skill\nLine two summary.\nLine three trigger.\nLine four ignored for frontmatter.\nLine five ignored.\n",
                encoding="utf-8",
            )

            s_unclosed = root / "skills" / "unclosed" / "SKILL.md"
            s_unclosed.parent.mkdir(parents=True)
            s_unclosed.write_text(
                "---\nname: unclosed\ndescription: Missing closing fence.\nExtra body line.\n",
                encoding="utf-8",
            )

            s_empty = root / "skills" / "empty" / "SKILL.md"
            s_empty.parent.mkdir(parents=True)
            s_empty.write_text("   \n\n", encoding="utf-8")

            s_rule = root / ".claude" / "rules" / "style.md"
            s_rule.parent.mkdir(parents=True)
            s_rule.write_text("# Style\nKeep functions small.\nPrefer pure helpers.\nExtra line.\n", encoding="utf-8")

            arts, _ = scan_paths([root])
            by_name = {a.metadata["skill_name"]: a for a in arts if a.kind == "skill"}

            self.assertEqual(by_name["triage"].metadata["frontmatter_tokens"], count_tokens(fm)[0])
            self.assertLess(by_name["triage"].metadata["frontmatter_tokens"], by_name["triage"].tokens)

            plain_expected = "# Plain Skill\nLine two summary.\nLine three trigger."
            self.assertEqual(by_name["plain"].metadata["frontmatter_tokens"], count_tokens(plain_expected)[0])

            unclosed_expected = "---\nname: unclosed\ndescription: Missing closing fence."
            self.assertEqual(by_name["unclosed"].metadata["frontmatter_tokens"], count_tokens(unclosed_expected)[0])

            self.assertEqual(by_name["empty"].metadata["frontmatter_tokens"], 0)

            rule_expected = "# Style\nKeep functions small.\nPrefer pure helpers."
            self.assertEqual(by_name["style"].metadata["frontmatter_tokens"], count_tokens(rule_expected)[0])


if __name__ == "__main__":
    unittest.main()
