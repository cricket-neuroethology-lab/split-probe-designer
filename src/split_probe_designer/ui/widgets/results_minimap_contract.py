from __future__ import annotations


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
