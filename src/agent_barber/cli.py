"""Command-line interface for agent-barber."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Optional

from . import __version__
from .analyzer import HARNESS_MODES, analyze
from .economics import MODEL_PRESETS, simulate_session
from .reporter import render_comparison_markdown, render_json, render_markdown
from .scanner import parse_trace, scan_paths


def _write_or_print(content: str, out_path: Optional[str]) -> None:
    if out_path:
        dest = Path(out_path).expanduser()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        print(f"Wrote report to {dest}")
    else:
        print(content)


def _validate_numeric(args: argparse.Namespace) -> Optional[str]:
    if args.turns < 1:
        return "--turns must be >= 1"
    if args.append_tokens < 0:
        return "--append-tokens must be >= 0"
    fb = getattr(args, "fail_below", None)
    if fb is not None and not (0 <= fb <= 100):
        return "--fail-below must be between 0 and 100"
    return None


def _cmd_audit(args: argparse.Namespace) -> int:
    err = _validate_numeric(args)
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2

    paths = [Path(p) for p in args.paths]
    scan_stats: Dict[str, int] = {}
    try:
        artifacts, tok_mode = scan_paths(
            paths, follow_symlinks=args.follow_symlinks, stats=scan_stats
        )
        trace = parse_trace(Path(args.trace).expanduser()) if args.trace else None
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    extra_notes: List[str] = []
    skipped = scan_stats.get("skipped_symlinks", 0)
    if skipped > 0:
        extra_notes.append(
            f"Skipped {skipped} symlink(s) (symlinks are disabled by default). "
            "Re-run with --follow-symlinks or audit the symlink target directory directly."
        )

    result = analyze(
        artifacts,
        [str(p) for p in paths],
        tok_mode,
        trace=trace,
        harness=args.harness,
        extra_notes=extra_notes,
    )

    projected_trimmed = max(0, result.eager_tokens - result.estimated_eager_tokens_reducible)
    econ = simulate_session(
        prefix_tokens=result.eager_tokens,
        trimmed_prefix_tokens=projected_trimmed,
        turns=args.turns,
        avg_turn_append_tokens=args.append_tokens,
        model_key=args.model,
    )

    output = render_json(result, econ) if args.format == "json" else render_markdown(result, econ)
    _write_or_print(output, args.out)

    if args.fail_below is not None:
        if result.status == "no_artifacts" or result.readiness_score is None:
            print(
                "FAIL: no supported agent context artifacts found (score N/A)",
                file=sys.stderr,
            )
            return 1
        if result.readiness_score < args.fail_below:
            print(
                f"FAIL: Prefix Hygiene Score {result.readiness_score} < threshold {args.fail_below}",
                file=sys.stderr,
            )
            return 1
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    err = _validate_numeric(args)
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2

    before_path = Path(args.before_dir)
    after_path = Path(args.after_dir)
    before_stats: Dict[str, int] = {}
    after_stats: Dict[str, int] = {}
    try:
        b_arts, b_mode = scan_paths(
            [before_path], follow_symlinks=args.follow_symlinks, stats=before_stats
        )
        a_arts, a_mode = scan_paths(
            [after_path], follow_symlinks=args.follow_symlinks, stats=after_stats
        )
        before_trace = parse_trace(Path(args.trace).expanduser()) if args.trace else None
        after_trace = (
            parse_trace(Path(args.after_trace).expanduser()) if args.after_trace else None
        )
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    b_notes: List[str] = []
    if before_stats.get("skipped_symlinks", 0) > 0:
        b_notes.append(
            f"Skipped {before_stats['skipped_symlinks']} symlink(s) (symlinks are disabled by default). "
            "Re-run with --follow-symlinks or audit the symlink target directory directly."
        )
    a_notes: List[str] = []
    if after_stats.get("skipped_symlinks", 0) > 0:
        a_notes.append(
            f"Skipped {after_stats['skipped_symlinks']} symlink(s) (symlinks are disabled by default). "
            "Re-run with --follow-symlinks or audit the symlink target directory directly."
        )

    before_res = analyze(
        b_arts,
        [str(before_path)],
        b_mode,
        trace=before_trace,
        harness=args.harness,
        extra_notes=b_notes,
    )
    after_res = analyze(
        a_arts,
        [str(after_path)],
        a_mode,
        trace=after_trace,
        harness=args.harness,
        extra_notes=a_notes,
    )

    econ = simulate_session(
        prefix_tokens=before_res.eager_tokens,
        trimmed_prefix_tokens=after_res.eager_tokens,
        turns=args.turns,
        avg_turn_append_tokens=args.append_tokens,
        model_key=args.model,
    )
    output = render_comparison_markdown(
        before_res, after_res, econ, after_trace_provided=(after_trace is not None)
    )
    _write_or_print(output, args.out)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-barber",
        description="Give your bloated AI agent a haircut: zero-dependency context linter and KV-cache cost auditor (inspired by TRIZ trimming).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("audit", help="Audit one or more directories/files.")
    p_audit.add_argument("paths", nargs="+", help="Paths to scan (dirs or files).")
    p_audit.add_argument("--trace", help="Optional JSON/JSONL agent trace file.")
    p_audit.add_argument(
        "--harness",
        choices=list(HARNESS_MODES),
        default="claude-code",
        help="Target agent harness for skill loading semantics (default: claude-code).",
    )
    p_audit.add_argument(
        "--model",
        choices=sorted(MODEL_PRESETS.keys()),
        default="claude_sonnet",
        help="Input-token pricing preset (default: claude_sonnet).",
    )
    p_audit.add_argument("--turns", type=int, default=30)
    p_audit.add_argument("--append-tokens", type=int, default=600)
    p_audit.add_argument(
        "--follow-symlinks",
        action="store_true",
        default=False,
        help="Follow symlinked files and skill directories (avoid on untrusted repos).",
    )
    p_audit.add_argument("--format", choices=["md", "json"], default="md")
    p_audit.add_argument("--out", help="Write report to file path.")
    p_audit.add_argument("--fail-below", type=int, help="Exit 1 if Prefix Hygiene Score < N.")
    p_audit.set_defaults(func=_cmd_audit)

    p_cmp = sub.add_parser("compare", help="Compare before vs after context directories.")
    p_cmp.add_argument("before_dir")
    p_cmp.add_argument("after_dir")
    p_cmp.add_argument("--trace", help="Optional JSON/JSONL trace for before_dir.")
    p_cmp.add_argument("--after-trace", help="Optional JSON/JSONL trace for after_dir.")
    p_cmp.add_argument(
        "--harness",
        choices=list(HARNESS_MODES),
        default="claude-code",
        help="Target agent harness for skill loading semantics (default: claude-code).",
    )
    p_cmp.add_argument(
        "--model",
        choices=sorted(MODEL_PRESETS.keys()),
        default="claude_sonnet",
    )
    p_cmp.add_argument("--turns", type=int, default=30)
    p_cmp.add_argument("--append-tokens", type=int, default=600)
    p_cmp.add_argument(
        "--follow-symlinks",
        action="store_true",
        default=False,
        help="Follow symlinked files and skill directories (avoid on untrusted repos).",
    )
    p_cmp.add_argument("--out", help="Write comparison report to file path.")
    p_cmp.set_defaults(func=_cmd_compare)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
