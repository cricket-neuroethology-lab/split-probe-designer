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
