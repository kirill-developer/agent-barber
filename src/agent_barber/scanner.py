"""Recursive, symlink-safe scanner for agent context files and JSONL traces."""
from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .tokens import count_tokens

IGNORED_DIRS: Set[str] = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".next",
    ".nuxt",
    "target",
    "vendor",
    "out",
    "coverage",
    ".terraform",
    ".tox",
    ".gradle",
    "DerivedData",
    "site-packages",
    ".eggs",
}

MAX_CONTEXT_BYTES = 2 * 1024 * 1024  # 2 MiB safety cap per context file
MAX_JSON_SNIFF_BYTES = 256 * 1024    # 256 KiB cap for generic JSON schema sniffing

INSTRUCTION_NAMES: Set[str] = {
    "agents.md",
    "claude.md",
    "claude.local.md",
    "gemini.md",
    "cursorrules",
    ".cursorrules",
    ".clinerules",
    ".windsurfrules",
    "conventions.md",
    "copilot-instructions.md",
}

NON_AGENT_HOOK_PARENTS: Set[str] = {
    "src",
    "web",
    "app",
    "frontend",
    "components",
    "client",
    "ui",
    "packages",
    "mods",
}

AGENT_DOT_DIRS: Set[str] = {
    ".claude",
    ".agent",
    ".agents",
    ".codex",
    ".cursor",
    ".windsurf",
    ".github",
}

MCP_CONFIG_NAMES: Set[str] = {
    ".mcp.json",
    "mcp.json",
    "mcp_config.json",
}

HOOK_EXTS: Set[str] = {".py", ".sh", ".js", ".ts"}


@dataclass
class Artifact:
    path: Path
    rel_path: str
    kind: str  # instruction | skill | mcp_config | mcp_schema | hook
    content: str
    tokens: int
    lines: int
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class TraceSummary:
    path: str
    turns: int
    declared_tools: List[str] = field(default_factory=list)
    used_tool_counts: Dict[str, int] = field(default_factory=dict)
    oversized_tool_outputs: List[Dict[str, Any]] = field(default_factory=list)
    total_tool_output_tokens: int = 0
    trace_format: str = "generic"
    total_input_tokens: int = 0
    total_cache_read_tokens: int = 0
    total_output_tokens: int = 0


def _is_within_root(target: Path, root_real: Path, root_is_file: bool) -> bool:
    try:
        resolved = Path(os.path.realpath(str(target)))
        if root_is_file:
            return resolved == root_real
        resolved.relative_to(root_real)
        return True
    except ValueError:
        return False


def _read_bounded_text(path: Path, max_bytes: int = MAX_CONTEXT_BYTES) -> Optional[str]:
    try:
        st = os.stat(str(path))
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
        return None
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None


def _has_yaml_frontmatter(text: str) -> bool:
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return False
    return any(ln.strip() == "---" for ln in lines[1:30])


def _classify_and_read(path: Path) -> Tuple[Optional[str], Optional[str]]:
    name_lower = path.name.lower()
    parts_lower = [p.lower() for p in path.parts]
    in_agent_dot_dir = any(p in AGENT_DOT_DIRS for p in parts_lower)

    if name_lower in INSTRUCTION_NAMES or (
        name_lower.startswith("system_prompt")
        and path.suffix.lower() in {".md", ".txt"}
    ):
        return "instruction", _read_bounded_text(path)

    if name_lower == "skill.md":
        return "skill", _read_bounded_text(path)

    if name_lower == "instructions.md":
        content = _read_bounded_text(path)
        if content is not None and (in_agent_dot_dir or _has_yaml_frontmatter(content)):
            return "skill", content
        return None, None

    if (
        ".github" in parts_lower
        and "instructions" in parts_lower
        and name_lower.endswith(".instructions.md")
    ):
        return "skill", _read_bounded_text(path)

    if (
        ".claude" in parts_lower
        and ("agents" in parts_lower or "commands" in parts_lower)
        and path.suffix.lower() == ".md"
    ):
        return "skill", _read_bounded_text(path)

    if ".windsurf" in parts_lower and "rules" in parts_lower and path.suffix.lower() == ".md":
        return "skill", _read_bounded_text(path)

    if "rules" in parts_lower and path.suffix.lower() == ".md":
        content = _read_bounded_text(path)
        if content is not None and (in_agent_dot_dir or _has_yaml_frontmatter(content)):
            return "skill", content
        return None, None

    if ".cursor" in parts_lower and path.suffix.lower() == ".mdc":
        return "skill", _read_bounded_text(path)

    if name_lower in MCP_CONFIG_NAMES:
        return "mcp_config", _read_bounded_text(path)

    if path.parent.name.lower() == "hooks" and path.suffix.lower() in HOOK_EXTS:
        parent_parts = [p.lower() for p in path.parent.parts[:-1]]
        parent_in_agent_dot = any(p in AGENT_DOT_DIRS for p in parent_parts)
        in_non_agent_tree = any(p in NON_AGENT_HOOK_PARENTS for p in parent_parts)
        if parent_in_agent_dot or not in_non_agent_tree:
            return "hook", _read_bounded_text(path)

    if path.suffix.lower() == ".json":
        if "mcp_schemas" in parts_lower:
            return "mcp_schema", _read_bounded_text(path)
        raw = _read_bounded_text(path, max_bytes=MAX_JSON_SNIFF_BYTES)
        if raw is None:
            return None, None
        # Cheap substring pre-check avoids json.loads() on arbitrary lockfiles/fixtures.
        if '"inputSchema"' not in raw and '"parameters"' not in raw and '"function"' not in raw:
            return None, None
        try:
            data = json.loads(raw)
        except Exception:
            return None, None
        if isinstance(data, dict) and (
            ("name" in data and ("inputSchema" in data or "parameters" in data))
            or (
                "function" in data
                and isinstance(data["function"], dict)
                and "name" in data["function"]
            )
        ):
            return "mcp_schema", raw

    return None, None


def _rel_display(path: Path, roots: List[Path]) -> str:
    for root in roots:
        try:
            rel = path.relative_to(root)
            if len(roots) > 1:
                return f"{root.name}/{rel.as_posix()}"
            return rel.as_posix()
        except ValueError:
            continue
    return path.name


def _server_name_from_schema(path: Path, root_list: List[Path]) -> str:
    parts = list(path.parts)
    for i, part in enumerate(parts):
        if part.lower() == "mcp_schemas" and i + 1 < len(parts) - 1:
            return parts[i + 1]
    parent = path.parent.name
    if parent.lower() == "mcp_schemas":
        return "mcp_default"
    return parent


def _extract_schema_metadata(path: Path, content: str, roots: List[Path]) -> Dict[str, Any]:
    meta: Dict[str, Any] = {
        "server": _server_name_from_schema(path, roots),
        "tool_name": path.stem,
        "defer_loading": False,
    }
    try:
        data = json.loads(content)
        if isinstance(data, dict):
            if "function" in data and isinstance(data["function"], dict):
                fn = data["function"]
                meta["tool_name"] = str(fn.get("name") or path.stem)
                meta["defer_loading"] = bool(
                    fn.get("defer_loading") or data.get("defer_loading", False)
                )
            else:
                meta["tool_name"] = str(data.get("name") or path.stem)
                meta["defer_loading"] = bool(data.get("defer_loading", False))
            if data.get("server"):
                meta["server"] = str(data["server"])
    except Exception:
        pass
    return meta


def _extract_mcp_config_metadata(content: str) -> Dict[str, Any]:
    servers: Dict[str, Dict[str, Any]] = {}
    try:
        data = json.loads(content)
        raw_servers = data.get("mcpServers") or data.get("servers") or {}
        if isinstance(raw_servers, dict):
            for sname, scfg in raw_servers.items():
                if isinstance(scfg, dict):
                    servers[str(sname)] = {
                        "defer_loading": bool(scfg.get("defer_loading", False)),
                        "disabled": bool(scfg.get("disabled", False)),
                        "tools": scfg.get("tools", []),
                    }
    except Exception:
        pass
    return {"servers": servers}


def _iter_files(
    root: Path,
    follow_symlinks: bool,
    stats: Optional[Dict[str, int]] = None,
) -> List[Path]:
    found: List[Path] = []
    if not root.exists():
        raise FileNotFoundError(f"Path does not exist: {root}")
    if root.is_file():
        return [root]

    visited_dirs: Set[str] = set()
    root_real = Path(os.path.realpath(str(root)))
    for dirpath, dirnames, filenames in os.walk(str(root), followlinks=follow_symlinks):
        real_dir = os.path.realpath(dirpath)
        if real_dir in visited_dirs:
            dirnames[:] = []
            continue
        if not follow_symlinks and not _is_within_root(
            Path(real_dir), root_real, root_is_file=False
        ):
            dirnames[:] = []
            continue
        visited_dirs.add(real_dir)

        # Keep .github/ (for .github/copilot-instructions.md); skip only .git.
        kept_dirs: List[str] = []
        for d in sorted(dirnames):
            if d in IGNORED_DIRS or d == ".git":
                continue
            if not follow_symlinks and (Path(dirpath) / d).is_symlink():
                if stats is not None:
                    stats["skipped_symlinks"] = stats.get("skipped_symlinks", 0) + 1
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for fname in sorted(filenames):
            found.append(Path(dirpath) / fname)
    return found


def scan_paths(
    paths: List[Path],
    follow_symlinks: bool = False,
    stats: Optional[Dict[str, int]] = None,
) -> Tuple[List[Artifact], str]:
    """Scan directories or files for agent context artifacts."""
    if stats is not None:
        stats["skipped_symlinks"] = stats.get("skipped_symlinks", 0)
    resolved_roots = [p.expanduser() for p in paths]
    artifacts: List[Artifact] = []
    seen_real_files: Set[str] = set()
    tokenizer_mode = "estimated"

    for root in resolved_roots:
        if not root.exists():
            raise FileNotFoundError(f"Path does not exist: {root}")
        root_is_file = root.is_file()
        root_real = Path(os.path.realpath(str(root)))
        for fpath in _iter_files(root, follow_symlinks=follow_symlinks, stats=stats):
            if not follow_symlinks:
                if fpath.is_symlink():
                    if stats is not None:
                        stats["skipped_symlinks"] = stats.get("skipped_symlinks", 0) + 1
                    continue
                if not _is_within_root(fpath, root_real, root_is_file=root_is_file):
                    continue
            real_file = os.path.realpath(str(fpath))
            if real_file in seen_real_files:
                continue
            kind, content = _classify_and_read(fpath)
            if kind is None or content is None:
                continue
            seen_real_files.add(real_file)
            toks, tokenizer_mode = count_tokens(content)
            lines = content.count("\n") + (1 if content else 0)
            metadata: Dict[str, Any] = {}
            if kind == "mcp_schema":
                metadata = _extract_schema_metadata(fpath, content, resolved_roots)
            elif kind == "mcp_config":
                metadata = _extract_mcp_config_metadata(content)
            elif kind == "skill":
                if fpath.name.lower() == "skill.md":
                    skill_name = fpath.parent.name
                elif fpath.name.lower() == "instructions.md" and fpath.parent.name:
                    skill_name = f"{fpath.parent.name}/instructions"
                else:
                    skill_name = fpath.stem
                metadata["skill_name"] = skill_name
                metadata["frontmatter_tokens"] = _extract_skill_frontmatter_tokens(content)
            artifacts.append(
                Artifact(
                    path=fpath,
                    rel_path=_rel_display(fpath, resolved_roots),
                    kind=kind,
                    content=content,
                    tokens=toks,
                    lines=lines,
                    metadata=metadata,
                )
            )

    # Propagate server-level `defer_loading` and `disabled` scoped to each `.mcp.json` directory.
    config_scopes: List[Tuple[Path, Set[str], Set[str]]] = []
    for art in artifacts:
        if art.kind == "mcp_config":
            deferred_set: Set[str] = set()
            disabled_set: Set[str] = set()
            for sname, scfg in art.metadata.get("servers", {}).items():
                if scfg.get("disabled"):
                    disabled_set.add(sname.lower())
                elif scfg.get("defer_loading"):
                    deferred_set.add(sname.lower())
            if deferred_set or disabled_set:
                scope_dir = Path(os.path.realpath(str(art.path.parent)))
                config_scopes.append((scope_dir, deferred_set, disabled_set))

    if config_scopes:
        for art in artifacts:
            if art.kind != "mcp_schema":
                continue
            art_real = Path(os.path.realpath(str(art.path)))
            srv = str(art.metadata.get("server", "")).lower()
            for scope_dir, deferred_set, disabled_set in config_scopes:
                try:
                    art_real.relative_to(scope_dir)
                except ValueError:
                    continue
                if srv in disabled_set:
                    art.metadata["disabled"] = True
                    art.metadata["defer_loading"] = False
                elif srv in deferred_set:
                    art.metadata["defer_loading"] = True

    return artifacts, tokenizer_mode


def _extract_skill_frontmatter_tokens(content: str) -> int:
    """Count tokens in YAML ---...--- frontmatter, or first 3 non-empty lines."""
    text = content.lstrip("\ufeff")
    if not text.strip():
        return 0
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                fm_block = "\n".join(lines[: i + 1])
                toks, _ = count_tokens(fm_block)
                return toks
    first_three = [ln for ln in lines if ln.strip()][:3]
    toks, _ = count_tokens("\n".join(first_three))
    return toks


def _stringify_content(content: Any) -> str:
    """Flatten string, Anthropic content block lists, or JSON values to text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                itype = str(item.get("type") or "").lower()
                src = item.get("source")
                # Skip binary / base64 image payloads so they are not tokenized as prose.
                if itype == "image" or (
                    isinstance(src, dict) and str(src.get("type") or "").lower() == "base64"
                ):
                    continue
                if isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif "content" in item:
                    parts.append(_stringify_content(item["content"]))
                else:
                    parts.append(json.dumps(item))
            else:
                parts.append(str(item))
        return "\n".join(p for p in parts if p)
    return json.dumps(content)


def _extract_declared_tool_names(raw_tools: Any, target: Set[str]) -> None:
    """Extract tool names from OpenAI, Anthropic, or plain-string tool declarations."""
    if isinstance(raw_tools, str):
        try:
            raw_tools = json.loads(raw_tools)
        except Exception:
            return
    if not isinstance(raw_tools, list):
        return
    for item in raw_tools:
        if isinstance(item, str):
            target.add(item)
        elif isinstance(item, dict):
            fn = item.get("function")
            if isinstance(fn, dict) and fn.get("name"):
                target.add(str(fn["name"]))
            elif item.get("name"):
                target.add(str(item["name"]))


def _record_tool_output(
    content: Any,
    tool_name: str,
    turn_num: int,
    oversized: List[Dict[str, Any]],
) -> int:
    text = _stringify_content(content)
    toks, _ = count_tokens(text)
    if toks >= 1500:
        oversized.append(
            {
                "turn": turn_num,
                "tool": tool_name,
                "tokens": toks,
            }
        )
    return toks


def _is_claude_code_records(records: List[Dict[str, Any]]) -> bool:
    for obj in records:
        if obj.get("type") in {"assistant", "user"}:
            msg = obj.get("message")
            if isinstance(msg, dict) and isinstance(msg.get("content"), list):
                return True
    return False


def _is_otel_langfuse_obj(obj: Dict[str, Any]) -> bool:
    return isinstance(obj.get("observations"), list) or isinstance(obj.get("spans"), list)


def _is_api_log_records(records: List[Dict[str, Any]]) -> bool:
    for obj in records:
        if (
            isinstance(obj.get("messages"), list)
            or isinstance(obj.get("input"), list)
            or isinstance(obj.get("output"), list)
            or isinstance(obj.get("choices"), list)
        ):
            return True
    return False


def _parse_claude_code_trace(records: List[Dict[str, Any]], trace_path: Path) -> TraceSummary:
    declared_set: Set[str] = set()
    used_counts: Dict[str, int] = {}
    oversized: List[Dict[str, Any]] = []
    tool_id_to_name: Dict[str, str] = {}
    total_tool_out_tokens = 0
    turns = 0

    for obj in records:
        _extract_declared_tool_names(obj.get("declared_tools"), declared_set)
        _extract_declared_tool_names(obj.get("tools"), declared_set)

        rec_type = obj.get("type")
        msg = obj.get("message")
        if rec_type not in {"assistant", "user"} or not isinstance(msg, dict):
            continue

        _extract_declared_tool_names(msg.get("declared_tools"), declared_set)
        _extract_declared_tool_names(msg.get("tools"), declared_set)

        explicit_turn = obj.get("turn")
        if isinstance(explicit_turn, int) and not isinstance(explicit_turn, bool):
            turn_num = explicit_turn
            turns = max(turns, turn_num)
        else:
            turns += 1
            turn_num = turns

        content = msg.get("content")
        if not isinstance(content, list):
            continue

        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "tool_use":
                name = block.get("name")
                tool_id = block.get("id")
                if name:
                    n = str(name)
                    used_counts[n] = used_counts.get(n, 0) + 1
                    if tool_id is not None:
                        tool_id_to_name[str(tool_id)] = n
            elif btype == "tool_result":
                t_use_id = block.get("tool_use_id")
                if t_use_id is not None:
                    tname = tool_id_to_name.get(
                        str(t_use_id), str(block.get("name") or "unknown_tool")
                    )
                else:
                    tname = str(block.get("name") or "unknown_tool")
                total_tool_out_tokens += _record_tool_output(
                    block.get("content", ""), tname, turn_num, oversized
                )

    return TraceSummary(
        path=str(trace_path),
        turns=turns or max(1, len(records)),
        declared_tools=sorted(declared_set),
        used_tool_counts=used_counts,
        oversized_tool_outputs=oversized,
        total_tool_output_tokens=total_tool_out_tokens,
        trace_format="claude_code",
    )


def _process_api_item(
    item: Dict[str, Any],
    turn_num: int,
    tool_id_to_name: Dict[str, str],
    used_counts: Dict[str, int],
    oversized: List[Dict[str, Any]],
) -> int:
    """Process one message/item from an OpenAI or Anthropic API log."""
    added_tokens = 0
    role = item.get("role")
    itype = item.get("type")

    # OpenAI Chat Completions tool_calls on assistant message
    tool_calls = item.get("tool_calls")
    if isinstance(tool_calls, list):
        for tc in tool_calls:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            name = tc.get("name") or fn.get("name")
            tc_id = tc.get("id") or tc.get("call_id")
            if name:
                n = str(name)
                used_counts[n] = used_counts.get(n, 0) + 1
                if tc_id is not None:
                    tool_id_to_name[str(tc_id)] = n

    # Legacy OpenAI function_call field
    fc = item.get("function_call")
    if isinstance(fc, dict) and fc.get("name"):
        n = str(fc["name"])
        used_counts[n] = used_counts.get(n, 0) + 1

    # OpenAI Responses API function_call / tool_use item
    if itype in {"function_call", "tool_call", "tool_use"} and item.get("name"):
        n = str(item["name"])
        used_counts[n] = used_counts.get(n, 0) + 1
        call_id = item.get("call_id") or item.get("id")
        if call_id is not None:
            tool_id_to_name[str(call_id)] = n

    # OpenAI Responses API function_call_output / top-level tool_result item
    if itype in {"function_call_output", "tool_result"}:
        call_id = item.get("call_id") or item.get("tool_use_id") or item.get("id")
        if call_id is not None:
            tname = tool_id_to_name.get(
                str(call_id), str(item.get("name") or item.get("tool_name") or "unknown_tool")
            )
        else:
            tname = str(item.get("name") or item.get("tool_name") or "unknown_tool")
        payload = item.get("output") if item.get("output") is not None else item.get("content", "")
        added_tokens += _record_tool_output(payload, tname, turn_num, oversized)

    # OpenAI Chat Completions role: "tool" / "function"
    if role in {"tool", "function"}:
        tc_id = item.get("tool_call_id")
        fallback_name = str(item.get("name") or item.get("tool_name") or "unknown_tool")
        tname = tool_id_to_name.get(str(tc_id), fallback_name) if tc_id is not None else fallback_name
        added_tokens += _record_tool_output(item.get("content", ""), tname, turn_num, oversized)

    # Anthropic tool_use / tool_result blocks inside content list
    content = item.get("content")
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "tool_use":
                name = block.get("name")
                tool_id = block.get("id")
                if name:
                    n = str(name)
                    used_counts[n] = used_counts.get(n, 0) + 1
                    if tool_id is not None:
                        tool_id_to_name[str(tool_id)] = n
            elif btype == "tool_result":
                t_use_id = block.get("tool_use_id")
                fallback_name = str(block.get("name") or "unknown_tool")
                tname = (
                    tool_id_to_name.get(str(t_use_id), fallback_name)
                    if t_use_id is not None
                    else fallback_name
                )
                added_tokens += _record_tool_output(
                    block.get("content", ""), tname, turn_num, oversized
                )

    return added_tokens


def _parse_api_log_trace(records: List[Dict[str, Any]], trace_path: Path) -> TraceSummary:
    declared_set: Set[str] = set()
    used_counts: Dict[str, int] = {}
    oversized: List[Dict[str, Any]] = []
    tool_id_to_name: Dict[str, str] = {}
    total_tool_out_tokens = 0
    turns = 0

    for rec in records:
        _extract_declared_tool_names(rec.get("tools"), declared_set)
        _extract_declared_tool_names(rec.get("declared_tools"), declared_set)

        items: List[Dict[str, Any]] = []
        for list_key in ("messages", "input", "output"):
            seq = rec.get(list_key)
            if isinstance(seq, list):
                items.extend(x for x in seq if isinstance(x, dict))

        choices = rec.get("choices")
        if isinstance(choices, list):
            for ch in choices:
                if isinstance(ch, dict) and isinstance(ch.get("message"), dict):
                    items.append(ch["message"])

        rec_turn_started = False
        for item in items:
            role = item.get("role")
            itype = item.get("type")
            if role in {"user", "assistant"} or itype in {"function_call", "tool_call", "tool_use"}:
                turns += 1
                rec_turn_started = True
            elif not rec_turn_started and turns == 0:
                turns = 1
                rec_turn_started = True
            total_tool_out_tokens += _process_api_item(
                item, max(1, turns), tool_id_to_name, used_counts, oversized
            )

    return TraceSummary(
        path=str(trace_path),
        turns=turns or max(1, len(records)),
        declared_tools=sorted(declared_set),
        used_tool_counts=used_counts,
        oversized_tool_outputs=oversized,
        total_tool_output_tokens=total_tool_out_tokens,
        trace_format="api_log",
    )


def _normalize_otel_attrs(raw_attrs: Any) -> Dict[str, Any]:
    if isinstance(raw_attrs, dict):
        return raw_attrs
    out: Dict[str, Any] = {}
    if isinstance(raw_attrs, list):
        for entry in raw_attrs:
            if not isinstance(entry, dict) or "key" not in entry:
                continue
            key = str(entry["key"])
            val = entry.get("value")
            if isinstance(val, dict):
                for vk in ("stringValue", "intValue", "doubleValue", "boolValue"):
                    if vk in val:
                        out[key] = val[vk]
                        break
                else:
                    out[key] = val
            else:
                out[key] = val
    return out


def _parse_otel_langfuse_trace(data: Dict[str, Any], trace_path: Path) -> TraceSummary:
    declared_set: Set[str] = set()
    used_counts: Dict[str, int] = {}
    oversized: List[Dict[str, Any]] = []
    total_tool_out_tokens = 0

    _extract_declared_tool_names(data.get("tools"), declared_set)
    _extract_declared_tool_names(data.get("declared_tools"), declared_set)

    items: List[Dict[str, Any]] = []
    if isinstance(data.get("observations"), list):
        items.extend(x for x in data["observations"] if isinstance(x, dict))
    if isinstance(data.get("spans"), list):
        items.extend(x for x in data["spans"] if isinstance(x, dict))

    parent_ids: Set[str] = set()
    for item in items:
        for pk in (
            "parentObservationId",
            "parentSpanId",
            "parent_span_id",
            "parent_observation_id",
            "parent_id",
        ):
            pval = item.get(pk)
            if pval is not None and str(pval):
                parent_ids.add(str(pval))

    generation_turns = 0
    tool_events = 0
    explicit_max_turn = 0

    for idx, item in enumerate(items, start=1):
        attrs = _normalize_otel_attrs(item.get("attributes"))
        meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}

        _extract_declared_tool_names(meta.get("tools"), declared_set)
        _extract_declared_tool_names(meta.get("declared_tools"), declared_set)
        _extract_declared_tool_names(attrs.get("tools"), declared_set)
        _extract_declared_tool_names(attrs.get("declared_tools"), declared_set)

        obs_type = str(item.get("type") or item.get("kind") or "").upper()
        if obs_type == "GENERATION":
            generation_turns += 1

        explicit_turn = item.get("turn") if item.get("turn") is not None else meta.get("turn")
        if isinstance(explicit_turn, int) and not isinstance(explicit_turn, bool):
            explicit_max_turn = max(explicit_max_turn, explicit_turn)
            turn_num = explicit_turn
        else:
            turn_num = generation_turns if generation_turns > 0 else idx

        explicit_tool = (
            item.get("tool_name")
            or item.get("tool")
            or meta.get("tool_name")
            or attrs.get("tool.name")
            or attrs.get("gen_ai.tool.name")
            or attrs.get("tool_name")
        )

        output: Any = item.get("output")
        if output is None:
            for ok in ("tool.output", "gen_ai.tool.output", "output.value", "output"):
                if ok in attrs:
                    output = attrs[ok]
                    break

        item_id = item.get("id") or item.get("spanId") or item.get("span_id")
        is_parent = item_id is not None and str(item_id) in parent_ids
        is_tool = bool(explicit_tool) or (obs_type == "TOOL" and not is_parent)

        if not is_tool:
            continue

        tool_events += 1
        tname = str(explicit_tool or item.get("name") or "unknown_tool")
        used_counts[tname] = used_counts.get(tname, 0) + 1
        if output is not None:
            total_tool_out_tokens += _record_tool_output(output, tname, turn_num, oversized)

    turns = explicit_max_turn or generation_turns or tool_events or len(items)
    return TraceSummary(
        path=str(trace_path),
        turns=turns or 1,
        declared_tools=sorted(declared_set),
        used_tool_counts=used_counts,
        oversized_tool_outputs=oversized,
        total_tool_output_tokens=total_tool_out_tokens,
        trace_format="otel_langfuse",
    )


def _parse_generic_trace(
    records: List[Tuple[int, Dict[str, Any]]], raw_line_count: int, trace_path: Path
) -> TraceSummary:
    declared_set: Set[str] = set()
    used_counts: Dict[str, int] = {}
    oversized: List[Dict[str, Any]] = []
    total_tool_out_tokens = 0
    turns = 0

    for idx, obj in records:
        raw_turn = obj.get("turn")
        if isinstance(raw_turn, int) and not isinstance(raw_turn, bool):
            turn_num = raw_turn
        else:
            turn_num = idx
        if obj.get("role") in {"user", "assistant"} or isinstance(raw_turn, int):
            turns = max(turns, turn_num)

        _extract_declared_tool_names(obj.get("declared_tools"), declared_set)

        # Tool calls in OpenAI / Anthropic / generic shapes
        tool_calls = obj.get("tool_calls") or []
        if isinstance(tool_calls, list):
            for tc in tool_calls:
                if not isinstance(tc, dict):
                    continue
                name = (
                    tc.get("name")
                    or (
                        tc.get("function", {})
                        if isinstance(tc.get("function"), dict)
                        else {}
                    ).get("name")
                )
                if name:
                    used_counts[str(name)] = used_counts.get(str(name), 0) + 1

        single_tool = obj.get("tool_name") or obj.get("tool")
        if single_tool and obj.get("role") in {"assistant", "tool_call", None}:
            if obj.get("event") in {"tool_call", "call"} or obj.get("role") == "tool_call":
                used_counts[str(single_tool)] = used_counts.get(str(single_tool), 0) + 1

        # Tool outputs
        if obj.get("role") == "tool" or obj.get("event") == "tool_result":
            content = obj.get("content", "")
            if not isinstance(content, str):
                content = json.dumps(content)
            toks, _ = count_tokens(content)
            total_tool_out_tokens += toks
            tname = str(obj.get("tool_name") or obj.get("name") or "unknown_tool")
            if toks >= 1500:
                oversized.append(
                    {
                        "turn": turn_num,
                        "tool": tname,
                        "tokens": toks,
                    }
                )

    return TraceSummary(
        path=str(trace_path),
        turns=turns or max(1, raw_line_count),
        declared_tools=sorted(declared_set),
        used_tool_counts=used_counts,
        oversized_tool_outputs=oversized,
        total_tool_output_tokens=total_tool_out_tokens,
        trace_format="generic",
    )


def _is_antigravity_records(records: List[Dict[str, Any]]) -> bool:
    for obj in records:
        if "step_index" in obj and obj.get("type") in {
            "USER_INPUT",
            "PLANNER_RESPONSE",
            "GENERIC",
            "SYSTEM_MESSAGE",
            "ERROR_MESSAGE",
        }:
            return True
    return False


def _parse_antigravity_trace(records: List[Dict[str, Any]], trace_path: Path) -> TraceSummary:
    """Parse Antigravity transcript.jsonl including tool outputs and real KV-cache telemetry."""
    used_counts: Dict[str, int] = {}
    oversized: List[Dict[str, Any]] = []
    total_tool_out_tokens = 0
    total_input_tokens = 0
    total_cache_read_tokens = 0
    total_output_tokens = 0
    model_turns = 0
    user_turns = 0
    pending_tool_names: List[str] = []

    for obj in records:
        rtype = obj.get("type")
        if rtype == "USER_INPUT":
            user_turns += 1
        elif rtype == "PLANNER_RESPONSE":
            model_turns += 1
            raw_in = obj.get("input_tokens")
            raw_cache = obj.get("cache_read_tokens")
            raw_out = obj.get("output_tokens")
            if isinstance(raw_in, int) and not isinstance(raw_in, bool):
                total_input_tokens += raw_in
            if isinstance(raw_cache, int) and not isinstance(raw_cache, bool):
                total_cache_read_tokens += raw_cache
            if isinstance(raw_out, int) and not isinstance(raw_out, bool):
                total_output_tokens += raw_out
            pending_tool_names = []
            for tc in obj.get("tool_calls") or []:
                if isinstance(tc, dict):
                    name = tc.get("name") or tc.get("tool_name")
                    if name:
                        tname = str(name)
                        used_counts[tname] = used_counts.get(tname, 0) + 1
                        pending_tool_names.append(tname)
        elif rtype == "GENERIC" and obj.get("source") == "MODEL":
            tname = pending_tool_names.pop(0) if pending_tool_names else "tool_output"
            content = obj.get("content", "")
            if content:
                total_tool_out_tokens += _record_tool_output(
                    content, tname, model_turns or user_turns or 1, oversized
                )

    turns = model_turns or user_turns or max(1, len(records))
    return TraceSummary(
        path=str(trace_path),
        turns=turns,
        declared_tools=[],
        used_tool_counts=used_counts,
        oversized_tool_outputs=oversized,
        total_tool_output_tokens=total_tool_out_tokens,
        trace_format="antigravity",
        total_input_tokens=total_input_tokens,
        total_cache_read_tokens=total_cache_read_tokens,
        total_output_tokens=total_output_tokens,
    )


def parse_trace(trace_path: Path) -> TraceSummary:
    """Auto-detect and parse agent traces (Antigravity, Claude Code, API logs, Langfuse/OTel, generic)."""
    text = trace_path.read_text(encoding="utf-8", errors="ignore")
    stripped = text.strip()

    # Check single JSON document first (covers otel_langfuse and single-object api_log).
    if stripped.startswith("{"):
        try:
            doc = json.loads(stripped)
        except Exception:
            doc = None
        if isinstance(doc, dict):
            if _is_otel_langfuse_obj(doc):
                return _parse_otel_langfuse_trace(doc, trace_path)
            if _is_antigravity_records([doc]):
                return _parse_antigravity_trace([doc], trace_path)
            if _is_claude_code_records([doc]):
                return _parse_claude_code_trace([doc], trace_path)
            if _is_api_log_records([doc]):
                return _parse_api_log_trace([doc], trace_path)

    lines = text.splitlines()
    indexed_records: List[Tuple[int, Dict[str, Any]]] = []
    for idx, raw in enumerate(lines, start=1):
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        if isinstance(obj, dict):
            indexed_records.append((idx, obj))

    records = [obj for _, obj in indexed_records]
    if _is_antigravity_records(records):
        return _parse_antigravity_trace(records, trace_path)
    if _is_claude_code_records(records):
        return _parse_claude_code_trace(records, trace_path)
    if _is_api_log_records(records):
        return _parse_api_log_trace(records, trace_path)
    return _parse_generic_trace(indexed_records, len(lines), trace_path)
