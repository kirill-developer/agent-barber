"""Static context analyzer inspired by TRIZ trimming (delete / reassign / self-deliver)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .scanner import Artifact, TraceSummary
from .tokens import count_tokens

HARNESS_MODES: Tuple[str, ...] = ("claude-code", "antigravity", "codex", "cursor", "generic")
LAZY_SKILL_HARNESSES: Set[str] = {"claude-code", "antigravity", "codex", "cursor"}

_STOPWORDS: Set[str] = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "will",
    "your", "you", "not", "use", "can", "into", "when", "all", "any", "should",
    "must", "have", "has", "been", "only", "also", "then", "than", "more", "most",
    "very", "each", "every", "our", "their", "they", "them", "its", "about", "over",
}

_NEGATION_PREFIX_RE = re.compile(
    r"\b(?:never|do\s+not|don't|don’t|avoid|stop|without|instead\s+of|rather\s+than)\s+$",
    re.I,
)

# Each tuple: (title, short_id, pat_a, pat_b, check_negation_on_b)
_CLASH_RULES: List[Tuple[str, str, re.Pattern[str], re.Pattern[str], bool]] = [
    (
        "Package manager conflict (uv vs pip/poetry)",
        "uv_vs_pip",
        re.compile(r"\b(?:always\s+use|exclusively\s+use|use)\s+uv\b", re.I),
        re.compile(r"\b(?:install\s+(?:packages?\s+)?(?:with|via|using)|always\s+use|use)\s+(?:pip3?|poetry)\b", re.I),
        True,
    ),
    (
        "JS package manager conflict (pnpm vs npm/yarn)",
        "pnpm_vs_npm",
        re.compile(r"\b(?:always\s+use|use)\s+pnpm\b", re.I),
        re.compile(r"\b(?:always\s+use|use|run)\s+(?:npm|yarn)\b", re.I),
        True,
    ),
    (
        "Verbosity conflict (concise vs exhaustive)",
        "concise_vs_exhaustive",
        re.compile(r"\b(?:be\s+(?:concise|brief|terse)|keep\s+(?:answers|responses|output)\s+short)\b", re.I),
        re.compile(
            r"\b(?:be\s+(?:exhaustive|comprehensive)|always\s+explain\s+every\s+step|detailed\s+walkthrough\s+for\s+every)\b",
            re.I,
        ),
        True,
    ),
    (
        "Autonomy conflict (proceed autonomously vs always confirm)",
        "autonomous_vs_confirm",
        re.compile(r"\b(?:never\s+ask\s+(?:for\s+)?(?:confirmation|permission)|proceed\s+autonomously|do\s+not\s+ask\s+before)\b", re.I),
        re.compile(r"\b(?:always\s+ask\s+(?:for\s+)?(?:confirmation|approval|permission)|ask\s+before\s+(?:every|any|making))\b", re.I),
        False,
    ),
    (
        "Testing conflict (always run tests vs skip tests)",
        "run_vs_skip_tests",
        re.compile(r"\b(?:always\s+run\s+(?:all\s+)?(?:unit\s+)?tests|never\s+skip\s+tests)\b", re.I),
        re.compile(r"\b(?:skip\s+tests|do\s+not\s+run\s+tests|never\s+run\s+tests)\b", re.I),
        True,
    ),
]

_CACHE_BUSTER_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("Dynamic timestamp/date placeholder", re.compile(r"\{\{\s*(?:date|timestamp|current_time|now|session_id|uuid)\s*\}\}", re.I)),
    ("Dynamic prefix instruction", re.compile(r"\b(?:prepend|include\s+at\s+the\s+top|put\s+at\s+the\s+start)[^\n.]{0,50}\b(?:date|timestamp|time|session\s*id|uuid)\b", re.I)),
    ("Inline current time/date directive", re.compile(r"\bcurrent\s+(?:utc\s+)?(?:date|time|timestamp)\s*(?::|=|\bis\s+(?:\d|\{\{|\{|\[|<|\$|\"|'))", re.I)),
]

# Note: telling an agent to *run* ruff/eslint/prettier is good practice (invoking the supersystem),
# so we only flag prose rules trying to make the LLM manually mimic deterministic formatting/JSON.
_PROSE_DETERMINISTIC_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("JSON validity / schema rule in prose", re.compile(r"\b(?:must\s+(?:strictly\s+)?output\s+valid\s+json|no\s+trailing\s+commas|output\s+must\s+match\s+the\s+schema|valid\s+json\s+only)\b", re.I)),
    ("Indentation / formatting rule in prose", re.compile(r"\b(?:[24]-space\s+indentation|use\s+(?:tabs|spaces)\s+only|max\s+line\s+length\s+\d+|single\s+quotes\s+only|double\s+quotes\s+only)\b", re.I)),
    ("Naming / regex convention in prose", re.compile(r"\b(?:strictly\s+use|every\s+identifier\s+must\s+use|must\s+follow)\s+(?:snake_case|camelCase|PascalCase|kebab-case)\b", re.I)),
]

_PARAMETRIC_SCAFFOLD_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("Generic Git tutorial", re.compile(r"\b(?:how\s+to\s+use\s+git|git\s+basics|creating\s+a\s+branch\s+with\s+git\s+checkout)\b", re.I)),
    ("Generic Python / coding best practices", re.compile(r"\b(?:python\s+best\s+practices|write\s+clean\s+and\s+readable\s+code|follow\s+pep\s*8|use\s+meaningful\s+variable\s+names|avoid\s+global\s+variables)\b", re.I)),
    ("Generic reasoning prompt boilerplate", re.compile(r"\b(?:think\s+step\s+by\s+step|take\s+a\s+deep\s+breath|you\s+are\s+a\s+world[- ]class|expert\s+software\s+engineer\s+who\s+writes)\b", re.I)),
    ("Generic error handling tutorial", re.compile(r"\b(?:always\s+handle\s+exceptions\s+gracefully|use\s+try[- ]except\s+blocks\s+to\s+catch\s+errors)\b", re.I)),
]

_ALWAYS_NEVER_RE = re.compile(r"\b(always|never)\s+([a-z][a-z0-9_-]*(?:\s+[a-z][a-z0-9_-]*){1,3})", re.I)
_INLINE_CODE_RE = re.compile(r"`([^`\n]{2,40})`")
_SEVERITY_WEIGHT = {"high": 3, "medium": 2, "low": 1}


@dataclass
class InventoryItem:
    id: str
    name: str
    kind: str
    tokens: int
    eager_tokens: int
    on_demand_tokens: int
    deferred_tokens: int
    artifacts_count: int
    mode: str  # Eager | On-demand (index eager) | Deferred | Disabled | Hook


@dataclass
class InteractionIssue:
    id: str
    function_type: str  # Harmful | Excessive | Poorly Controlled
    tr_task: str        # Task 1: Delete | Task 2: Reassign | Task 3: Self-Deliver
    severity: str       # high | medium | low
    title: str
    component_id: str
    locations: List[str]
    evidence: str
    recommendation: str
    estimated_tokens_saved: int
    cache_impact: str   # safe | fixes_cache_break | tail_only | on_demand
    pool_key: str = ""  # used for conservation-law deduplicated savings ledger


@dataclass
class AuditResult:
    target_paths: List[str]
    tokenizer_mode: str
    total_tokens: int
    eager_tokens: int
    deferred_tokens: int
    inventory: List[InventoryItem]
    raw_artifact_count: int
    issues: List[InteractionIssue]
    readiness_score: Optional[int]  # Prefix Hygiene Score (0-100) or None when no_artifacts
    library_score: Optional[int] = None  # On-Demand Library Score (0-100) or None
    status: str = "ok"  # ok | no_artifacts
    estimated_eager_tokens_reducible: int = 0
    trace_summary: Optional[TraceSummary] = None
    eager_mcp_tools: int = 0
    deferred_mcp_tools: int = 0
    disabled_mcp_tools: int = 0
    hooks_found: int = 0
    harness: str = "claude-code"
    on_demand_skill_tokens: int = 0
    notes: List[str] = field(default_factory=list)


def _skill_frontmatter_tokens(art: Artifact) -> int:
    fm_meta = art.metadata.get("frontmatter_tokens")
    if isinstance(fm_meta, int) and not isinstance(fm_meta, bool):
        return max(0, min(art.tokens, fm_meta))
    text = art.content.lstrip("\ufeff")
    if not text.strip():
        return 0
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                toks, _ = count_tokens("\n".join(lines[: i + 1]))
                return max(0, min(art.tokens, toks))
    first_three = [ln for ln in lines if ln.strip()][:3]
    toks, _ = count_tokens("\n".join(first_three))
    return max(0, min(art.tokens, toks))


def _skill_frontmatter_text(art: Artifact) -> str:
    lines = art.content.lstrip("\ufeff").splitlines()
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return "\n".join(lines[: i + 1])
    return "\n".join([ln for ln in lines if ln.strip()][:3])


def _strip_fenced_and_inline_code(content: str) -> str:
    """Replace fenced code bodies (exact fence length) and inline spans with spaces/blanks."""
    out: List[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in content.splitlines():
        stripped = line.lstrip()
        if not in_fence:
            m = re.match(r"^(`{3,}|~{3,})", stripped)
            if m:
                in_fence = True
                fence_char = m.group(1)[0]
                fence_len = len(m.group(1))
                out.append("")
                continue
            # Mask inline code spans with spaces to keep offsets aligned on the line.
            masked = re.sub(r"`[^`\n]*`", lambda match: " " * len(match.group(0)), line)
            out.append(masked)
        else:
            m = re.match(r"^(`{3,}|~{3,})\s*$", stripped)
            if m and m.group(1)[0] == fence_char and len(m.group(1)) >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0
            out.append("")
    return "\n".join(out)


def _paragraphs(text: str) -> List[Tuple[int, str]]:
    blocks: List[Tuple[int, str]] = []
    cur: List[str] = []
    start = 1
    for i, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            if cur:
                blocks.append((start, " ".join(cur)))
                cur = []
        else:
            if not cur:
                start = i
            cur.append(line.strip())
    if cur:
        blocks.append((start, " ".join(cur)))
    return blocks


def _norm_words(text: str) -> Set[str]:
    return {w for w in re.findall(r"[a-z0-9_]{3,}", text.lower()) if w not in _STOPWORDS}


def _line_snippet(lines: List[str], content: str, pos: int) -> Tuple[int, str]:
    line_no = content.count("\n", 0, pos) + 1
    snip = lines[line_no - 1].strip() if 0 <= line_no - 1 < len(lines) else ""
    return line_no, snip[:140]


def _is_negated(text: str, start: int) -> bool:
    prefix = text[max(0, start - 28) : start]
    return bool(_NEGATION_PREFIX_RE.search(prefix))


def _spans_overlap(a: Tuple[int, int], b: Tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _build_inventory(
    artifacts: List[Artifact], is_lazy: bool
) -> Tuple[List[InventoryItem], int, int, int]:
    items: List[InventoryItem] = []
    mcp_groups: Dict[str, List[Artifact]] = {}
    eager_mcp_tools = 0
    deferred_mcp_tools = 0
    disabled_mcp_tools = 0

    raw_skill_names: Dict[str, int] = {}
    for art in artifacts:
        if art.kind == "skill":
            sn = str(art.metadata.get("skill_name", art.path.stem))
            raw_skill_names[sn] = raw_skill_names.get(sn, 0) + 1

    parent_stem_counts: Dict[str, int] = {}
    for art in artifacts:
        if art.kind == "skill":
            sn = str(art.metadata.get("skill_name", art.path.stem))
            if raw_skill_names.get(sn, 0) > 1:
                ps = (
                    f"{art.path.parent.name}/{art.path.stem}"
                    if art.path.parent.name
                    else art.path.stem
                )
                parent_stem_counts[ps] = parent_stem_counts.get(ps, 0) + 1

    for art in artifacts:
        if art.kind == "mcp_schema":
            srv = str(art.metadata.get("server", "mcp_default"))
            mcp_groups.setdefault(srv, []).append(art)
        elif art.kind == "hook":
            items.append(
                InventoryItem(
                    id=f"hook_{re.sub(r'[^a-z0-9]+', '_', art.path.stem.lower())}"[:32],
                    name=art.rel_path,
                    kind="hook",
                    tokens=0,
                    eager_tokens=0,
                    on_demand_tokens=0,
                    deferred_tokens=0,
                    artifacts_count=1,
                    mode="Hook",
                )
            )
        elif art.kind == "skill":
            sname = str(art.metadata.get("skill_name", art.path.stem))
            if raw_skill_names.get(sname, 0) > 1:
                ps = (
                    f"{art.path.parent.name}/{art.path.stem}"
                    if art.path.parent.name
                    else art.path.stem
                )
                sname = ps if parent_stem_counts.get(ps, 0) == 1 else art.rel_path
            if is_lazy:
                fm = _skill_frontmatter_tokens(art)
                items.append(
                    InventoryItem(
                        id=f"skill_{re.sub(r'[^a-z0-9]+', '_', sname.lower())}"[:32],
                        name=f"skill:{sname}",
                        kind="skill",
                        tokens=art.tokens,
                        eager_tokens=fm,
                        on_demand_tokens=max(0, art.tokens - fm),
                        deferred_tokens=0,
                        artifacts_count=1,
                        mode="On-demand (index eager)",
                    )
                )
            else:
                items.append(
                    InventoryItem(
                        id=f"skill_{re.sub(r'[^a-z0-9]+', '_', sname.lower())}"[:32],
                        name=f"skill:{sname}",
                        kind="skill",
                        tokens=art.tokens,
                        eager_tokens=art.tokens,
                        on_demand_tokens=0,
                        deferred_tokens=0,
                        artifacts_count=1,
                        mode="Eager",
                    )
                )
        else:
            items.append(
                InventoryItem(
                    id=f"{art.kind}_{re.sub(r'[^a-z0-9]+', '_', art.rel_path.lower()).strip('_')}"[:32],
                    name=art.rel_path,
                    kind=art.kind,
                    tokens=art.tokens,
                    eager_tokens=art.tokens,
                    on_demand_tokens=0,
                    deferred_tokens=0,
                    artifacts_count=1,
                    mode="Eager",
                )
            )

    for srv, group in sorted(mcp_groups.items()):
        e_tok = 0
        d_tok = 0
        for a in group:
            if a.metadata.get("disabled"):
                disabled_mcp_tools += 1
            elif a.metadata.get("defer_loading"):
                deferred_mcp_tools += 1
                d_tok += a.tokens
            else:
                eager_mcp_tools += 1
                e_tok += a.tokens
        if d_tok == 0 and e_tok == 0:
            mode = "Disabled"
        elif e_tok == 0 and d_tok > 0:
            mode = "Deferred"
        elif d_tok > 0:
            mode = "Mixed"
        else:
            mode = "Eager"
        items.append(
            InventoryItem(
                id=f"mcp_{re.sub(r'[^a-z0-9]+', '_', srv.lower())}"[:32],
                name=f"mcp:{srv} ({len(group)} tools)",
                kind="mcp_server",
                tokens=e_tok + d_tok,
                eager_tokens=e_tok,
                on_demand_tokens=0,
                deferred_tokens=d_tok,
                artifacts_count=len(group),
                mode=mode,
            )
        )

    items.sort(key=lambda c: (-c.eager_tokens, -c.tokens, c.name))
    return items, eager_mcp_tools, deferred_mcp_tools, disabled_mcp_tools


def _detect_clashes(
    prepared: List[Tuple[Artifact, str, List[str]]], is_lazy: bool
) -> List[InteractionIssue]:
    issues: List[InteractionIssue] = []
    idx = 1
    claimed_lines: Set[Tuple[str, int]] = set()

    for title, short_id, pat_a, pat_b, check_neg_b in _CLASH_RULES:
        hits_a: List[Tuple[Artifact, int, str, Tuple[int, int]]] = []
        hits_b: List[Tuple[Artifact, int, str, Tuple[int, int]]] = []
        for art, text, raw_lines in prepared:
            for m_a in pat_a.finditer(text):
                if _is_negated(text, m_a.start()):
                    continue
                ln, snip = _line_snippet(raw_lines, text, m_a.start())
                hits_a.append((art, ln, snip, m_a.span()))
                break
            for m_b in pat_b.finditer(text):
                if check_neg_b and _is_negated(text, m_b.start()):
                    continue
                # Skip if exact same file & overlapping span as pat_a (e.g. "Never skip tests").
                if any(
                    ha[0].rel_path == art.rel_path and _spans_overlap(ha[3], m_b.span())
                    for ha in hits_a
                ):
                    continue
                ln, snip = _line_snippet(raw_lines, text, m_b.start())
                hits_b.append((art, ln, snip, m_b.span()))
                break
        if hits_a and hits_b:
            involved = {h[0].rel_path: h[0] for h in hits_a + hits_b}
            locs = sorted({f"{h[0].rel_path}:{h[1]}" for h in hits_a + hits_b})
            for h in hits_a + hits_b:
                claimed_lines.add((h[0].rel_path, h[1]))
            all_skills = all(a.kind == "skill" for a in involved.values())
            cache_impact = "on_demand" if (is_lazy and all_skills) else "safe"
            pool_key = sorted(involved.keys())[0]
            issues.append(
                InteractionIssue(
                    id=f"CLASH-{idx:02d}",
                    function_type="Harmful",
                    tr_task="Harm Elimination (Contradiction / Separation)",
                    severity="high",
                    title=f"Context clash: {title}",
                    component_id="instructions",
                    locations=locs[:6],
                    evidence=f"Side A: \"{hits_a[0][2]}\" vs Side B: \"{hits_b[0][2]}\"",
                    recommendation="Keep one authoritative rule and delete the conflicting directive.",
                    estimated_tokens_saved=len(hits_b[0][2].split()) + 8,
                    cache_impact=cache_impact,
                    pool_key=pool_key,
                )
            )
            idx += 1

    # Generic direct "always X" vs "never X" (skipping lines already flagged by _CLASH_RULES).
    always_map: Dict[str, Tuple[Artifact, int, str]] = {}
    never_map: Dict[str, Tuple[Artifact, int, str]] = {}
    for art, text, raw_lines in prepared:
        for m in _ALWAYS_NEVER_RE.finditer(text):
            pol = m.group(1).lower()
            phrase = re.sub(r"\s+", " ", m.group(2).lower().strip())
            if len(phrase) < 6:
                continue
            ln, snip = _line_snippet(raw_lines, text, m.start())
            if (art.rel_path, ln) in claimed_lines:
                continue
            if pol == "always":
                always_map.setdefault(phrase, (art, ln, snip))
            else:
                never_map.setdefault(phrase, (art, ln, snip))

    for phrase in sorted(set(always_map.keys()) & set(never_map.keys())):
        a_art, a_ln, a_snip = always_map[phrase]
        n_art, n_ln, n_snip = never_map[phrase]
        all_skills = a_art.kind == "skill" and n_art.kind == "skill"
        cache_impact = "on_demand" if (is_lazy and all_skills) else "safe"
        issues.append(
            InteractionIssue(
                id=f"CLASH-{idx:02d}",
                function_type="Harmful",
                tr_task="Harm Elimination (Contradiction / Separation)",
                severity="high",
                title=f"Direct directive contradiction: always vs never \"{phrase}\"",
                component_id="instructions",
                locations=[f"{a_art.rel_path}:{a_ln}", f"{n_art.rel_path}:{n_ln}"],
                evidence=f"\"{a_snip}\" vs \"{n_snip}\"",
                recommendation="Resolve contradiction so a single unambiguous directive remains.",
                estimated_tokens_saved=min(n_art.tokens, len(n_snip.split()) + 6),
                cache_impact=cache_impact,
                pool_key=n_art.rel_path,
            )
        )
        idx += 1

    return issues


def _detect_cache_busters(
    artifacts: List[Artifact], is_lazy: bool
) -> List[InteractionIssue]:
    issues: List[InteractionIssue] = []
    idx = 1
    for art in artifacts:
        if art.kind == "hook" or art.metadata.get("disabled") or art.metadata.get("defer_loading"):
            continue
        if is_lazy and art.kind == "skill":
            # Only the YAML frontmatter/index is eager in lazy-skill harnesses.
            target_text = _strip_fenced_and_inline_code(_skill_frontmatter_text(art))
            raw_lines = _skill_frontmatter_text(art).splitlines()
        elif art.kind == "mcp_schema":
            target_text = art.content
            raw_lines = art.content.splitlines()
        elif art.kind == "instruction":
            target_text = _strip_fenced_and_inline_code(art.content)
            raw_lines = art.content.splitlines()
        else:
            continue

        for label, pat in _CACHE_BUSTER_PATTERNS:
            m = pat.search(target_text)
            if m:
                ln, snip = _line_snippet(raw_lines, target_text, m.start())
                issues.append(
                    InteractionIssue(
                        id=f"CACHE-{idx:02d}",
                        function_type="Harmful",
                        tr_task="Harm Elimination (Contradiction / Separation)",
                        severity="high",
                        title=f"KV-cache prefix buster: {label}",
                        component_id=art.rel_path,
                        locations=[f"{art.rel_path}:{ln}"],
                        evidence=f"\"{snip}\"",
                        recommendation="Remove dynamic runtime values from the static prefix; append them in the user/tool message tail instead.",
                        estimated_tokens_saved=min(art.tokens, len(snip.split()) + 4),
                        cache_impact="fixes_cache_break",
                        pool_key=art.rel_path,
                    )
                )
                idx += 1
    return issues


def _detect_duplicates(
    prose_artifacts: List[Artifact], is_lazy: bool
) -> List[InteractionIssue]:
    issues: List[InteractionIssue] = []
    entries: List[Tuple[Artifact, int, str, Set[str], Set[str], int]] = []
    for art in prose_artifacts:
        for ln, blk in _paragraphs(art.content):
            if len(blk.split()) < 20:
                continue
            wset = _norm_words(blk)
            if len(wset) < 10:
                continue
            ic_set = set(_INLINE_CODE_RE.findall(blk))
            toks, _ = count_tokens(blk)
            entries.append((art, ln, blk, wset, ic_set, toks))

    matched_blocks: Set[Tuple[str, int]] = set()
    dup_by_pair: Dict[Tuple[str, str], Dict[str, object]] = {}

    for i in range(len(entries)):
        a1, ln1, blk1, s1, ic1, t1 = entries[i]
        len1 = len(s1)
        for j in range(i + 1, len(entries)):
            a2, ln2, blk2, s2, ic2, t2 = entries[j]
            if a1.rel_path == a2.rel_path:
                continue
            # Cheap cardinality bound before set intersection.
            len2 = len(s2)
            if (min(len1, len2) / max(len1, len2)) < 0.72:
                continue
            bkey2 = (a2.rel_path, ln2)
            if bkey2 in matched_blocks:
                continue
            union_len = len(s1 | s2)
            if union_len == 0:
                continue
            jacc = len(s1 & s2) / union_len
            if jacc >= 0.72:
                if (ic1 - ic2) and (ic2 - ic1):
                    continue
                matched_blocks.add(bkey2)
                key = tuple(sorted([a1.rel_path, a2.rel_path]))
                bucket = dup_by_pair.setdefault(
                    key,  # type: ignore[arg-type]
                    {
                        "tokens": 0,
                        "locs": [],
                        "sample": blk2[:120],
                        "max_sim": 0.0,
                        "cap": min(a1.tokens, a2.tokens),
                        "a1": a1,
                        "a2": a2,
                    },
                )
                cap = int(bucket["cap"])  # type: ignore[arg-type]
                bucket["tokens"] = min(cap, int(bucket["tokens"]) + min(t1, t2))  # type: ignore[arg-type]
                locs = bucket["locs"]
                if isinstance(locs, list):
                    locs.extend([f"{a1.rel_path}:{ln1}", f"{a2.rel_path}:{ln2}"])
                bucket["max_sim"] = max(float(bucket["max_sim"]), jacc)  # type: ignore[arg-type]

    for idx, (pair, data) in enumerate(sorted(dup_by_pair.items()), start=1):
        saved = int(data["tokens"])  # type: ignore[arg-type]
        locs = sorted(set(data["locs"]))[:6]  # type: ignore[arg-type]
        sim = float(data["max_sim"])  # type: ignore[arg-type]
        a1 = data["a1"]  # type: ignore[assignment]
        a2 = data["a2"]  # type: ignore[assignment]
        all_skills = a1.kind == "skill" and a2.kind == "skill"  # type: ignore[attr-defined]
        cache_impact = "on_demand" if (is_lazy and all_skills) else "safe"
        issues.append(
            InteractionIssue(
                id=f"DUP-{idx:02d}",
                function_type="Excessive",
                tr_task="Task 1: Delete",
                severity="high" if saved >= 200 else "medium",
                title=f"Cross-file duplication: {pair[0]} <-> {pair[1]}",
                component_id=pair[1],
                locations=locs,
                evidence=f"Similarity {sim:.0%}; sample: \"{data['sample']}\"",
                recommendation=f"Keep one canonical source ({pair[0]}) and replace duplicated sections in {pair[1]} with a 1-line pointer.",
                estimated_tokens_saved=saved,
                cache_impact=cache_impact,
                pool_key=pair[1],
            )
        )
    return issues


def _detect_bloat(artifacts: List[Artifact], is_lazy: bool) -> List[InteractionIssue]:
    issues: List[InteractionIssue] = []
    idx = 1
    mcp_eager: Dict[str, List[Artifact]] = {}

    for art in artifacts:
        if art.kind == "instruction":
            if art.tokens > 3000:
                issues.append(
                    InteractionIssue(
                        id=f"BLOAT-{idx:02d}",
                        function_type="Excessive",
                        tr_task="Task 1: Delete",
                        severity="high",
                        title=f"Oversized always-on instruction file ({art.tokens:,} tok)",
                        component_id=art.rel_path,
                        locations=[art.rel_path],
                        evidence=f"{art.tokens:,} tokens ({art.lines} lines) loaded on every turn.",
                        recommendation="Trim to non-inferable repo landmines (<600 tokens); move domain details into on-demand skills.",
                        estimated_tokens_saved=max(0, art.tokens - 500),
                        cache_impact="safe",
                        pool_key=art.rel_path,
                    )
                )
                idx += 1
            elif art.tokens > 1500:
                issues.append(
                    InteractionIssue(
                        id=f"BLOAT-{idx:02d}",
                        function_type="Excessive",
                        tr_task="Task 1: Delete",
                        severity="medium",
                        title=f"Bloated always-on instruction file ({art.tokens:,} tok)",
                        component_id=art.rel_path,
                        locations=[art.rel_path],
                        evidence=f"{art.tokens:,} tokens ({art.lines} lines) exceed 1,500-token target.",
                        recommendation="Remove generic guidance and move domain details into on-demand skills.",
                        estimated_tokens_saved=max(0, art.tokens - 600),
                        cache_impact="safe",
                        pool_key=art.rel_path,
                    )
                )
                idx += 1
        elif art.kind == "skill" and art.tokens > 1500:
            sname = str(art.metadata.get("skill_name", art.path.stem))
            sev = "high" if art.tokens > 3000 else "medium"
            if is_lazy:
                fm_toks = _skill_frontmatter_tokens(art)
                body_toks = max(0, art.tokens - fm_toks)
                evidence = (
                    f"{art.tokens:,} tokens ({art.lines} lines) in one SKILL.md entrypoint "
                    f"({fm_toks:,} tok eager index, {body_toks:,} tok on-demand body)."
                )
                cache_impact = "on_demand"
            else:
                evidence = f"{art.tokens:,} tokens ({art.lines} lines) in one SKILL.md entrypoint."
                cache_impact = "safe"
            issues.append(
                InteractionIssue(
                    id=f"BLOAT-{idx:02d}",
                    function_type="Excessive",
                    tr_task="Segmentation / Lazy Loading",
                    severity=sev,
                    title=f"Oversized skill doc: {sname} ({art.tokens:,} tok)",
                    component_id=f"skill:{sname}",
                    locations=[art.rel_path],
                    evidence=evidence,
                    recommendation="Split into a slim index SKILL.md (<900 tok) plus on-demand reference files.",
                    estimated_tokens_saved=max(0, int(art.tokens * 0.60)),
                    cache_impact=cache_impact,
                    pool_key=art.rel_path,
                )
            )
            idx += 1
        elif (
            art.kind == "mcp_schema"
            and not art.metadata.get("defer_loading")
            and not art.metadata.get("disabled")
        ):
            srv = str(art.metadata.get("server", "mcp_default"))
            mcp_eager.setdefault(srv, []).append(art)

    total_eager_tools = sum(len(v) for v in mcp_eager.values())
    total_eager_tokens = sum(a.tokens for v in mcp_eager.values() for a in v)
    if total_eager_tools > 10 or total_eager_tokens > 2500:
        server_summary = ", ".join(
            f"{srv} ({len(arts)} tools, {sum(a.tokens for a in arts):,} tok)"
            for srv, arts in sorted(mcp_eager.items())
        )
        est_saved = int(total_eager_tokens * 0.80)
        issues.append(
            InteractionIssue(
                id=f"BLOAT-{idx:02d}",
                function_type="Excessive",
                tr_task="Task 2: Reassign",
                severity="high",
                title=f"Eager MCP schema bloat ({total_eager_tools} tools, {total_eager_tokens:,} tok)",
                component_id="mcp_eager_tools",
                locations=[f"server:{s}" for s in sorted(mcp_eager.keys())][:6],
                evidence=server_summary,
                recommendation="Mark niche MCP servers `defer_loading: true` (lazy tool loading preserves prefix caching).",
                estimated_tokens_saved=est_saved,
                cache_impact="safe",
                pool_key="mcp_eager_tools",
            )
        )

    return issues


def _detect_prose_deterministic(
    prepared: List[Tuple[Artifact, str, List[str]]], is_lazy: bool
) -> List[InteractionIssue]:
    issues: List[InteractionIssue] = []
    idx = 1
    for art, text, raw_lines in prepared:
        matched_lines: Set[int] = set()
        matched_labels: List[str] = []
        tok_est = 0
        for label, pat in _PROSE_DETERMINISTIC_PATTERNS:
            for m in pat.finditer(text):
                ln, snip = _line_snippet(raw_lines, text, m.start())
                if ln not in matched_lines:
                    matched_lines.add(ln)
                    tok_est += max(8, len(snip.split()) + 4)
                matched_labels.append(f"{label} (\"{snip[:80]}\")")
        if matched_lines:
            cache_impact = "on_demand" if (is_lazy and art.kind == "skill") else "safe"
            issues.append(
                InteractionIssue(
                    id=f"REASGN-{idx:02d}",
                    function_type="Poorly Controlled",
                    tr_task="Task 2: Reassign",
                    severity="medium",
                    title=f"Prose-enforced deterministic rules in {art.rel_path}",
                    component_id=art.rel_path,
                    locations=[f"{art.rel_path}:{ln}" for ln in sorted(matched_lines)][:6],
                    evidence="; ".join(matched_labels[:3]),
                    recommendation="Move deterministic checks out of prose into JSON Schema, structured outputs, hooks, or linters.",
                    estimated_tokens_saved=min(art.tokens, tok_est),
                    cache_impact=cache_impact,
                    pool_key=art.rel_path,
                )
            )
            idx += 1
    return issues


def _detect_parametric_scaffolding(
    prepared: List[Tuple[Artifact, str, List[str]]], is_lazy: bool
) -> List[InteractionIssue]:
    issues: List[InteractionIssue] = []
    idx = 1
    for art, text, raw_lines in prepared:
        hits: List[str] = []
        labels: List[str] = []
        tok_est = 0
        for label, pat in _PARAMETRIC_SCAFFOLD_PATTERNS:
            m = pat.search(text)
            if m:
                ln, snip = _line_snippet(raw_lines, text, m.start())
                hits.append(f"{art.rel_path}:{ln}")
                labels.append(f"{label} (\"{snip[:80]}\")")
                tok_est += max(10, len(snip.split()) + 4)
        tree_lines = [ln for ln in art.content.splitlines() if "├──" in ln or "└──" in ln]
        if len(tree_lines) >= 15:
            hits.append(art.rel_path)
            labels.append(f"Static directory tree ({len(tree_lines)} lines)")
            toks_tree, _ = count_tokens("\n".join(tree_lines))
            tok_est += toks_tree
        if hits:
            cache_impact = "on_demand" if (is_lazy and art.kind == "skill") else "safe"
            issues.append(
                InteractionIssue(
                    id=f"SELF-{idx:02d}",
                    function_type="Excessive",
                    tr_task="Task 3: Self-Deliver",
                    severity="medium" if tok_est >= 120 else "low",
                    title=f"Generic scaffolding the model already knows in {art.rel_path}",
                    component_id=art.rel_path,
                    locations=sorted(set(hits))[:6],
                    evidence="; ".join(labels[:3]),
                    recommendation="Remove generic tutorials and large pasted directory trees; keep only non-inferable constraints.",
                    estimated_tokens_saved=min(art.tokens, tok_est),
                    cache_impact=cache_impact,
                    pool_key=art.rel_path,
                )
            )
            idx += 1
    return issues


def _detect_trace_issues(
    artifacts: List[Artifact], trace: TraceSummary
) -> Tuple[List[InteractionIssue], List[str]]:
    issues: List[InteractionIssue] = []
    notes: List[str] = []
    idx = 1
    used = set(trace.used_tool_counts.keys())

    schema_tools = [
        a
        for a in artifacts
        if a.kind == "mcp_schema"
        and not a.metadata.get("defer_loading")
        and not a.metadata.get("disabled")
    ]
    schema_names = {str(a.metadata.get("tool_name", a.path.stem)) for a in schema_tools}
    declared = set(trace.declared_tools)

    # Guard against comparing unrelated trace declared_tools against repo schemas.
    if schema_tools and declared and not (schema_names & declared):
        notes.append(
            f"Trace declared tools ({len(declared)}) do not overlap repo MCP schemas ({len(schema_names)}); skipped schema dead-tool check."
        )
    elif schema_tools:
        dead_schemas = [
            a for a in schema_tools if str(a.metadata.get("tool_name", a.path.stem)) not in used
        ]
        if dead_schemas:
            dead_toks = sum(a.tokens for a in dead_schemas)
            sample_names = [str(a.metadata.get("tool_name", a.path.stem)) for a in dead_schemas[:6]]
            issues.append(
                InteractionIssue(
                    id=f"TRACE-{idx:02d}",
                    function_type="Excessive",
                    tr_task="Task 1: Delete",
                    severity="high" if dead_toks >= 1000 else "medium",
                    title=f"Unused eager MCP tools in trace ({len(dead_schemas)}/{len(schema_tools)} never called)",
                    component_id="mcp_eager_tools",
                    locations=[a.rel_path for a in dead_schemas[:6]],
                    evidence=f"0 calls across {trace.turns} trace turns: {', '.join(sample_names)}" + ("..." if len(dead_schemas) > 6 else ""),
                    recommendation="Verify across multiple sessions, then delete truly dead tools or set `defer_loading: true`.",
                    estimated_tokens_saved=dead_toks,
                    cache_impact="safe",
                    pool_key="mcp_eager_tools",
                )
            )
            idx += 1
    elif declared:
        unused_declared = sorted(declared - used)
        if unused_declared:
            issues.append(
                InteractionIssue(
                    id=f"TRACE-{idx:02d}",
                    function_type="Excessive",
                    tr_task="Task 1: Delete",
                    severity="medium",
                    title=f"Unused declared tools in trace ({len(unused_declared)}/{len(declared)} never called)",
                    component_id="trace_declared_tools",
                    locations=[trace.path],
                    evidence=f"0 calls across {trace.turns} trace turns: {', '.join(unused_declared[:8])}",
                    recommendation="Verify across multiple sessions, then remove or defer rarely used tool definitions.",
                    estimated_tokens_saved=0,
                    cache_impact="tail_only",
                    pool_key="trace_declared_tools",
                )
            )
            idx += 1

    if trace.oversized_tool_outputs:
        total_over = sum(int(o["tokens"]) for o in trace.oversized_tool_outputs)
        est_tail_saved = int(total_over * 0.70)
        sample = ", ".join(
            f"turn {o['turn']} {o['tool']} ({o['tokens']:,} tok)"
            for o in trace.oversized_tool_outputs[:4]
        )
        issues.append(
            InteractionIssue(
                id=f"TRACE-{idx:02d}",
                function_type="Excessive",
                tr_task="Task 2: Reassign",
                severity="high",
                title=f"Oversized raw tool outputs in trace ({len(trace.oversized_tool_outputs)} payloads, {total_over:,} tok)",
                component_id="trace_tool_outputs",
                locations=[trace.path],
                evidence=sample,
                recommendation="Distill or offload raw tool outputs to files BEFORE appending to history (preserves prefix cache).",
                estimated_tokens_saved=est_tail_saved,
                cache_impact="tail_only",
                pool_key="trace_tool_outputs",
            )
        )

    return issues, notes


def _deduplicated_eager_savings(
    issues: List[InteractionIssue], pool_caps: Dict[str, int]
) -> int:
    """Conservation-law ledger: cap savings per pool so total never exceeds actual tokens."""
    by_pool: Dict[str, int] = {}
    for iss in issues:
        if iss.cache_impact in {"tail_only", "on_demand"}:
            continue
        key = iss.pool_key or iss.component_id
        by_pool[key] = max(by_pool.get(key, 0), iss.estimated_tokens_saved)
    total = 0
    for key, claimed in by_pool.items():
        cap = pool_caps.get(key, claimed)
        total += min(cap, claimed)
    return total


def _compute_scores(
    issues: List[InteractionIssue],
    eager_tokens: int,
    has_lazy_skills: bool,
) -> Tuple[int, Optional[int]]:
    """Compute honest Prefix Hygiene Score (0-100) and On-Demand Library Score (0-100)."""
    prefix_score = 100
    raw_bloat = 0
    raw_dup = 0
    raw_other = 0

    for issue in issues:
        if issue.cache_impact == "on_demand":
            if issue.id.startswith("BLOAT-"):
                raw_bloat += 10 if issue.severity == "high" else 5
            elif issue.id.startswith("DUP-"):
                raw_dup += 8 if issue.severity == "high" else 4
            else:
                raw_other += 6 if issue.severity == "high" else 3
            continue
        if issue.cache_impact == "tail_only":
            continue

        if issue.function_type == "Harmful":
            prefix_score -= 12 if issue.severity == "high" else 7
        elif issue.function_type == "Poorly Controlled":
            prefix_score -= 6 if issue.severity == "medium" else 9
        elif issue.id.startswith("BLOAT-"):
            prefix_score -= 10 if issue.severity == "high" else 5
        elif issue.id.startswith("DUP-"):
            prefix_score -= 8 if issue.severity == "high" else 4
        elif issue.id.startswith("TRACE-"):
            prefix_score -= 7 if issue.severity == "high" else 4
        else:
            prefix_score -= 4 if issue.severity == "medium" else 2

    if eager_tokens > 8000:
        prefix_score -= 8
    elif eager_tokens > 4000:
        prefix_score -= 4

    prefix_score = max(0, min(100, prefix_score))
    library_score: Optional[int] = None
    if has_lazy_skills:
        pen_bloat = (40.0 * raw_bloat) / (raw_bloat + 40.0) if raw_bloat > 0 else 0.0
        pen_dup = (40.0 * raw_dup) / (raw_dup + 80.0) if raw_dup > 0 else 0.0
        pen_other = (20.0 * raw_other) / (raw_other + 25.0) if raw_other > 0 else 0.0
        total_pen = round(pen_bloat + pen_dup + pen_other)
        if (raw_bloat + raw_dup + raw_other) > 0 and total_pen == 0:
            total_pen = 1
        library_score = max(0, min(100, 100 - total_pen))
    return prefix_score, library_score


def analyze(
    artifacts: List[Artifact],
    target_paths: List[str],
    tokenizer_mode: str,
    trace: Optional[TraceSummary] = None,
    harness: str = "claude-code",
    extra_notes: Optional[List[str]] = None,
) -> AuditResult:
    """Run static context analysis and TRIZ trimming diagnostics on scanned artifacts."""
    if harness not in HARNESS_MODES:
        raise ValueError(
            f"Unsupported harness: {harness!r}. Expected one of: {', '.join(HARNESS_MODES)}"
        )

    is_lazy = harness in LAZY_SKILL_HARNESSES
    if not artifacts and trace is None:
        empty_notes = list(extra_notes) if extra_notes else []
        empty_notes.append("No supported agent context files or exported MCP JSON schemas found.")
        return AuditResult(
            target_paths=target_paths,
            tokenizer_mode=tokenizer_mode,
            total_tokens=0,
            eager_tokens=0,
            deferred_tokens=0,
            inventory=[],
            raw_artifact_count=0,
            issues=[],
            readiness_score=None,
            library_score=None,
            status="no_artifacts",
            estimated_eager_tokens_reducible=0,
            trace_summary=None,
            harness=harness,
            notes=empty_notes,
        )

    inventory, eager_mcp_tools, deferred_mcp_tools, disabled_mcp_tools = _build_inventory(
        artifacts, is_lazy=is_lazy
    )
    hooks_found = sum(1 for a in artifacts if a.kind == "hook")

    eager_tokens = sum(item.eager_tokens for item in inventory)
    on_demand_skill_tokens = sum(item.on_demand_tokens for item in inventory)
    deferred_tokens = sum(item.deferred_tokens for item in inventory)
    total_tokens = eager_tokens + on_demand_skill_tokens + deferred_tokens

    # Build pool caps for conservation-law deduplicated savings ledger.
    pool_caps: Dict[str, int] = {}
    mcp_eager_cap = 0
    for art in artifacts:
        if art.kind == "hook" or art.metadata.get("disabled"):
            continue
        if art.kind == "mcp_schema":
            if not art.metadata.get("defer_loading"):
                mcp_eager_cap += art.tokens
        elif is_lazy and art.kind == "skill":
            pool_caps[art.rel_path] = _skill_frontmatter_tokens(art)
        else:
            pool_caps[art.rel_path] = art.tokens
    if mcp_eager_cap > 0:
        pool_caps["mcp_eager_tools"] = mcp_eager_cap

    prose_artifacts = [a for a in artifacts if a.kind in {"instruction", "skill"}]
    prepared_prose = [
        (a, _strip_fenced_and_inline_code(a.content), a.content.splitlines())
        for a in prose_artifacts
    ]

    issues: List[InteractionIssue] = []
    notes: List[str] = list(extra_notes) if extra_notes else []
    issues.extend(_detect_clashes(prepared_prose, is_lazy=is_lazy))
    issues.extend(_detect_cache_busters(artifacts, is_lazy=is_lazy))
    issues.extend(_detect_duplicates(prose_artifacts, is_lazy=is_lazy))
    issues.extend(_detect_bloat(artifacts, is_lazy=is_lazy))
    issues.extend(_detect_prose_deterministic(prepared_prose, is_lazy=is_lazy))
    issues.extend(_detect_parametric_scaffolding(prepared_prose, is_lazy=is_lazy))
    if trace is not None:
        t_issues, t_notes = _detect_trace_issues(artifacts, trace)
        issues.extend(t_issues)
        notes.extend(t_notes)

    issues.sort(
        key=lambda i: (_SEVERITY_WEIGHT.get(i.severity, 1) * 1000 + i.estimated_tokens_saved),
        reverse=True,
    )

    has_lazy_skills = is_lazy and any(a.kind == "skill" for a in artifacts)
    prefix_score, library_score = _compute_scores(
        issues=issues, eager_tokens=eager_tokens, has_lazy_skills=has_lazy_skills
    )
    est_reducible = _deduplicated_eager_savings(issues, pool_caps)

    return AuditResult(
        target_paths=target_paths,
        tokenizer_mode=tokenizer_mode,
        total_tokens=total_tokens,
        eager_tokens=eager_tokens,
        deferred_tokens=deferred_tokens,
        inventory=inventory,
        raw_artifact_count=len(artifacts),
        issues=issues,
        readiness_score=prefix_score,
        library_score=library_score,
        status="ok",
        estimated_eager_tokens_reducible=min(eager_tokens, est_reducible),
        trace_summary=trace,
        eager_mcp_tools=eager_mcp_tools,
        deferred_mcp_tools=deferred_mcp_tools,
        disabled_mcp_tools=disabled_mcp_tools,
        hooks_found=hooks_found,
        harness=harness,
        on_demand_skill_tokens=on_demand_skill_tokens,
        notes=notes,
    )
