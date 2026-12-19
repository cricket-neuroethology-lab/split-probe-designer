"""Plate display palette roles, independent from application chrome."""
from types import MappingProxyType


PLATE_TARGET_COLORS = (
    '#0072B2', '#D55E00', '#009E73', '#CC79A7', '#E69F00',
    '#56B4E9', '#6F4E7C', '#8A6D00', '#1B9E77', '#D95F02',
)
PLATE_DISPLAY_PALETTES = {
    'light': {'empty': '#EEF2F6', 'empty_border': '#A6B0BB', 'well_text_dark': '#111111', 'well_text_light': '#FFFFFF', 'pair_outline': '#18212B', 'hover_outline': '#18212B', 'history_warning': '#8A5600'},
    'dark': {'empty': '#2D343D', 'empty_border': '#65717E', 'well_text_dark': '#111111', 'well_text_light': '#FFFFFF', 'pair_outline': '#EEF2F6', 'hover_outline': '#EEF2F6', 'history_warning': '#F1C26E'},
}
PUBLICATION_PLATE_PALETTE_V1 = MappingProxyType({
    'version': 'PPLD_PUBLICATION_PLATE_PALETTE_V1', 'background': '#FFFFFF',
    'empty': '#F2F2F2', 'outline': '#222222', 'targets': PLATE_TARGET_COLORS,
})


def plate_display_palette(mode):
    key = 'dark' if str(mode or '').lower() == 'dark' else 'light'
    return MappingProxyType(PLATE_DISPLAY_PALETTES[key])
