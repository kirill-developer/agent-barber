"""KV-cache unit economics and session cost simulator (input tokens only)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict


@dataclass(frozen=True)
class ModelPreset:
    key: str
    label: str
    base_input_per_mtok: float
    write_mult: float
    read_mult: float
    min_cache_tokens: int
    source: str
    compressor_input_per_mtok: float = 0.15
    compressor_output_per_mtok: float = 0.60


MODEL_PRESETS: Dict[str, ModelPreset] = {
    "claude_sonnet": ModelPreset(
        key="claude_sonnet",
        label="Claude Sonnet (90% cache-read discount, 5m TTL)",
        base_input_per_mtok=3.00,
        write_mult=1.25,
        read_mult=0.10,
        min_cache_tokens=1024,
        source="Anthropic Claude Sonnet standard API (input-only)",
    ),
    "openai_gpt41": ModelPreset(
        key="openai_gpt41",
        label="OpenAI GPT-4.1 (75% cache-read discount)",
        base_input_per_mtok=2.00,
        write_mult=1.00,
        read_mult=0.25,
        min_cache_tokens=1024,
        source="OpenAI GPT-4.1 standard API (input-only)",
    ),
    "gemini_25_pro": ModelPreset(
        key="gemini_25_pro",
        label="Gemini 2.5 Pro (90% cache-read discount)",
        base_input_per_mtok=1.25,
        write_mult=1.00,
        read_mult=0.10,
        min_cache_tokens=2048,
        source="Google Gemini 2.5 Pro standard API (input-only)",
    ),
}


@dataclass
class EconomicsComparison:
    model_key: str
    model_label: str
    source: str
    min_cache_tokens: int
    turns: int
    baseline_prefix_tokens: int
    trimmed_prefix_tokens: int
    avg_turn_append_tokens: int
    baseline_session_usd: float
    naive_runtime_session_usd: float
    design_time_session_usd: float
    naive_cut_ratio: float
    naive_delta_pct: float
    design_time_delta_pct: float
    baseline_10k_usd: float
    naive_runtime_10k_usd: float
    design_time_10k_usd: float
    break_even_turns_50pct: float
    break_even_turns_20pct: float


def cache_break_even_turns(
    compression_ratio: float, write_mult: float, read_mult: float
) -> float:
    """Exact unchanged turns required to break even after invalidating a cached prefix."""
    if compression_ratio <= 0 or compression_ratio >= 1:
        raise ValueError("compression_ratio must be strictly between 0 and 1")
    if read_mult <= 0:
        raise ValueError("read_mult must be > 0")
    if write_mult < read_mult:
        raise ValueError("write_mult must be >= read_mult")
    retained = 1.0 - compression_ratio
    return ((write_mult - read_mult) * retained) / (read_mult * compression_ratio)


def _cached_loop_cost(
    prefix_tokens: int,
    turns: int,
    avg_append: int,
    price_per_tok: float,
    write_mult: float,
    read_mult: float,
    min_cache_tokens: int,
) -> float:
    """Compute input-token cost for an append-only loop respecting min_cache_tokens."""
    if turns <= 0:
        return 0.0
    cost = 0.0
    history_so_far = 0
    is_cached = False
    for t in range(turns):
        new_tokens = prefix_tokens if t == 0 else avg_append
        total_now = history_so_far + new_tokens
        if total_now < min_cache_tokens:
            # Below provider's minimum cacheable prefix: billed at 1.0x uncached input every turn.
            cost += total_now * price_per_tok
            is_cached = False
        elif not is_cached:
            cost += total_now * write_mult * price_per_tok
            is_cached = True
        else:
            cost += history_so_far * read_mult * price_per_tok
            cost += new_tokens * write_mult * price_per_tok
        history_so_far = total_now
    return cost


def simulate_session(
    prefix_tokens: int,
    trimmed_prefix_tokens: int,
    turns: int = 30,
    avg_turn_append_tokens: int = 600,
    model_key: str = "claude_sonnet",
) -> EconomicsComparison:
    """Compare Baseline vs Equal-Cut Mid-Loop Compression vs Design-Time Trimming (input-only)."""
    if model_key not in MODEL_PRESETS:
        raise ValueError(
            f"Unknown model preset: {model_key!r}. Expected one of: {', '.join(sorted(MODEL_PRESETS))}"
        )
    if turns < 1:
        raise ValueError("turns must be >= 1")
    if avg_turn_append_tokens < 0:
        raise ValueError("avg_turn_append_tokens must be >= 0")

    preset = MODEL_PRESETS[model_key]
    p = preset.base_input_per_mtok / 1_000_000.0
    p_comp_in = preset.compressor_input_per_mtok / 1_000_000.0
    p_comp_out = preset.compressor_output_per_mtok / 1_000_000.0

    prefix_tokens = max(0, prefix_tokens)
    trimmed_prefix_tokens = max(0, trimmed_prefix_tokens)

    baseline = _cached_loop_cost(
        prefix_tokens,
        turns,
        avg_turn_append_tokens,
        p,
        preset.write_mult,
        preset.read_mult,
        preset.min_cache_tokens,
    )
    design_time = _cached_loop_cost(
        trimmed_prefix_tokens,
        turns,
        avg_turn_append_tokens,
        p,
        preset.write_mult,
        preset.read_mult,
        preset.min_cache_tokens,
    )

    # Apples-to-apples midpoint runtime rewrite (same cut ratio as design-time when reducing,
    # capped at 90%; falls back to 50% when no reduction is modeled). No rewrite if turns == 1.
    if prefix_tokens > 0 and trimmed_prefix_tokens < prefix_tokens:
        cut_ratio = min(0.90, (prefix_tokens - trimmed_prefix_tokens) / prefix_tokens)
    else:
        cut_ratio = 0.50

    if turns <= 1 or prefix_tokens == 0:
        naive = baseline
    else:
        split = max(1, turns // 2)
        naive = _cached_loop_cost(
            prefix_tokens,
            split,
            avg_turn_append_tokens,
            p,
            preset.write_mult,
            preset.read_mult,
            preset.min_cache_tokens,
        )
        history_at_split = prefix_tokens + (split - 1) * avg_turn_append_tokens
        compressed_prefix = round(history_at_split * (1.0 - cut_ratio))
        naive += history_at_split * p_comp_in + compressed_prefix * p_comp_out
        # Re-seed next turn with compressed prefix + that turn's new append (no free append write!).
        remaining_turns = turns - split
        rem_history = compressed_prefix
        rem_cached = False
        for _ in range(remaining_turns):
            total_now = rem_history + avg_turn_append_tokens
            if total_now < preset.min_cache_tokens:
                naive += total_now * p
                rem_cached = False
            elif not rem_cached:
                naive += total_now * preset.write_mult * p
                rem_cached = True
            else:
                naive += rem_history * preset.read_mult * p
                naive += avg_turn_append_tokens * preset.write_mult * p
            rem_history = total_now

    naive_delta_pct = ((naive - baseline) / baseline * 100.0) if baseline > 0 else 0.0
    design_delta_pct = ((design_time - baseline) / baseline * 100.0) if baseline > 0 else 0.0

    return EconomicsComparison(
        model_key=preset.key,
        model_label=preset.label,
        source=preset.source,
        min_cache_tokens=preset.min_cache_tokens,
        turns=turns,
        baseline_prefix_tokens=prefix_tokens,
        trimmed_prefix_tokens=trimmed_prefix_tokens,
        avg_turn_append_tokens=avg_turn_append_tokens,
        baseline_session_usd=baseline,
        naive_runtime_session_usd=naive,
        design_time_session_usd=design_time,
        naive_cut_ratio=cut_ratio,
        naive_delta_pct=naive_delta_pct,
        design_time_delta_pct=design_delta_pct,
        baseline_10k_usd=baseline * 10_000,
        naive_runtime_10k_usd=naive * 10_000,
        design_time_10k_usd=design_time * 10_000,
        break_even_turns_50pct=cache_break_even_turns(0.50, preset.write_mult, preset.read_mult),
        break_even_turns_20pct=cache_break_even_turns(0.20, preset.write_mult, preset.read_mult),
    )
