from __future__ import annotations

import textwrap
from typing import Any


ANNOTATION_COLOR_HEX: dict[str, tuple[str, str]] = {
    "ORF": ("#D7E9FA", "#1E5A8A"),
    "UTR5": ("#FDE3C5", "#A65300"),
    "UTR3": ("#DDF2D8", "#2F6B2F"),
    "exon": ("#E9DDF6", "#5A3B8A"),
    "custom": ("#E5E5E5", "#555555"),
}

MINIMAP_RENDER_LAYER_ORDER = (
    "background",
    "target_bar_fill",
    "annotation_fill",
    "target_bar_border",
    "pair_tile",
    "annotation_label",
    "selected_candidate_foreground",
)


def _summary_value(value: Any, *, digits: int | None = None) -> str:
    if value is None or value == "":
        return "N/A"
    if digits is not None:
        try:
            return f"{float(value):.{digits}f}"
        except (TypeError, ValueError):
            pass
    text = str(value).strip()
    return text if text else "N/A"


def candidate_summary_text(record: dict[str, Any] | None) -> str:
    """Format one candidate from its stored row metadata for GUI tooltips."""
    row = dict(record or {})
    selected_pair = row.get("selected_adaptor_pair")
    selected_pair = selected_pair if isinstance(selected_pair, dict) else {}

    candidate_id = _summary_value(row.get("candidate_id"))
    rank = _summary_value(row.get("final_rank_display") or row.get("final_rank"))
    score = _summary_value(row.get("selection_score_display") or row.get("selection_score"), digits=2)
    target = _summary_value(row.get("target_display") or row.get("target_name") or row.get("target_id"))
    tile_start = _summary_value(row.get("tile_start_1based"))
    tile_end = _summary_value(row.get("tile_end_1based"))
    p1_len = _summary_value(row.get("left_len_nt"), digits=0)
    p2_len = _summary_value(row.get("right_len_nt"), digits=0)
    p1_tm = _summary_value(row.get("base_left_tm"), digits=1)
    p2_tm = _summary_value(row.get("base_right_tm"), digits=1)

    def gc_percent(key: str) -> str:
        value = row.get(key)
        if value is None or value == "":
            return "N/A"
        try:
            return f"{float(value) * 100.0:.0f}%"
        except (TypeError, ValueError):
            return _summary_value(value)

    structure = _summary_value(row.get("structure_qc_display"))
    adaptor = _summary_value(
        row.get("selected_adaptor_pair_name")
        or selected_pair.get("pair_name")
        or row.get("selected_adaptor_pair_id")
        or row.get("adapter_library_id")
    )
    target_lines = textwrap.wrap(target, width=84, break_long_words=True, break_on_hyphens=False) or ["N/A"]
    target_block = "Target: " + target_lines[0]
    if len(target_lines) > 1:
        target_block += "\n        " + "\n        ".join(target_lines[1:])
    return "\n".join(
        (
            f"Candidate: {candidate_id}",
            f"Rank: {rank}    Score: {score}",
            target_block,
            f"Tile: {tile_start}–{tile_end}",
            f"P1: {p1_len} nt    Tm {p1_tm} °C    GC {gc_percent('left_gc_fraction')}",
            f"P2: {p2_len} nt    Tm {p2_tm} °C    GC {gc_percent('right_gc_fraction')}",
            f"Structure QC: {structure}",
            f"Adaptor: {adaptor}",
        )
    )


def annotation_color_hex(annotation_type: str) -> tuple[str, str]:
    normalized = str(annotation_type or "").strip()
    return ANNOTATION_COLOR_HEX.get(normalized, ANNOTATION_COLOR_HEX["custom"])


def minimap_scale_length(*, selected_target_length: int, max_tile_end: int) -> int:
    selected = int(selected_target_length or 0)
    if selected > 0:
        return selected
    return max(int(max_tile_end or 0), 1)


def annotation_label_fits(*, label_width: int, interval_width: float, horizontal_padding: int = 4) -> bool:
    return int(label_width or 0) + int(horizontal_padding or 0) <= float(interval_width or 0)


def annotation_label_rect(
    *,
    interval_x0: float,
    interval_x1: float,
    bar_y: float,
    label_width: int,
    label_height: int,
    vertical_gap: int = 2,
) -> tuple[float, float, float, float]:
    width = max(1.0, float(label_width or 0))
    height = max(1.0, float(label_height or 0))
    center_x = (float(interval_x0) + float(interval_x1)) / 2.0
    x = center_x - width / 2.0
    y = float(bar_y) - height - int(vertical_gap or 0)
    return x, y, width, height
