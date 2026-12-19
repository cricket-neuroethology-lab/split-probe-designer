"""Theme-aware display palettes separated from the application interface."""
from types import MappingProxyType


SCIENTIFIC_PLOT_PALETTES = {
    "light": {"data_primary": "#1769AA", "data_secondary": "#7A4EAB", "reference": "#52606D", "threshold": "#C06A00", "excluded": "#A12622", "missing": "#8A96A3", "background": "#FFFFFF"},
    "dark": {"data_primary": "#75B9F0", "data_secondary": "#C6A2F2", "reference": "#B7C0CA", "threshold": "#F1B75A", "excluded": "#F29A94", "missing": "#77818D", "background": "#242A31"},
}
PROBE_PALETTES = {
    "light": {"background": "#FFFFFF", "p1": "#145DA0", "p2": "#B43A32", "target": "#18212B", "spacer": "#C76800", "adaptor": "#267A45", "adaptor_label": "#24623C", "gap": "#7B3FA1", "pairing": "#52606D", "pass": "#267A45", "fail": "#B43A32", "text": "#27313B", "divider": "#B8C1CA"},
    "dark": {"background": "#242A31", "p1": "#7DBAF2", "p2": "#FF9890", "target": "#EEF2F6", "spacer": "#FFB45D", "adaptor": "#83D39C", "adaptor_label": "#9BDEAE", "gap": "#D2A1F0", "pairing": "#B7C0CA", "pass": "#83D39C", "fail": "#FF9890", "text": "#DCE3EA", "divider": "#596572"},
}
QC_PALETTES = {
    "light": {"pass": "#236B3A", "warning": "#8A5600", "fail": "#A12622", "unknown": "#52606D"},
    "dark": {"pass": "#86D39B", "warning": "#F1C26E", "fail": "#F29A94", "unknown": "#B7C0CA"},
}
PUBLICATION_PALETTE_V1 = MappingProxyType({
    "version": "SPD_PUBLICATION_PALETTE_V1", "background": "#FFFFFF", "p1": "#0072B2",
    "p2": "#D55E00", "adaptor": "#009E73", "spacer": "#E69F00", "gap": "#CC79A7",
    "target": "#111111", "adaptor_label": "#24623C", "pairing": "#555555",
    "divider": "#BBBBBB", "pass": "#267A45", "fail": "#B43A32", "text": "#111111",
})


def _mode(mode: object) -> str:
    return "dark" if str(mode or "").lower() == "dark" else "light"


def scientific_plot_palette(mode: object):
    return MappingProxyType(SCIENTIFIC_PLOT_PALETTES[_mode(mode)])


def probe_palette(mode: object):
    return MappingProxyType(PROBE_PALETTES[_mode(mode)])


def qc_palette(mode: object):
    return MappingProxyType(QC_PALETTES[_mode(mode)])
