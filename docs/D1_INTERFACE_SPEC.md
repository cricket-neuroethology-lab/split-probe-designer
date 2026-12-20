# D1 Shared Interface Specification

SPD and PPLD use the same persistent Light/Dark theme contract. The main-tab
theme control is a single, icon-free capsule toggle based on `QAbstractButton`.

- Track: 44 × 24 logical pixels, neutral theme-specific fill.
- Knob: 18 logical pixels with 3 logical pixels of inner padding.
- Light: knob left, white fill, black outline.
- Dark: knob right, black fill, white outline.
- Placement: vertically centred at the right side of the main tab row, with a
  12 logical pixel right margin.
- Input: the full track is clickable; Space, Enter, and Return are supported.
- Accessibility: accessible name `Color theme`; the tooltip describes the
  theme that will be selected.
- Rendering: Qt vector drawing with antialiasing and logical coordinates.
- Behaviour: the theme changes immediately through the existing theme manager
  and persists through `QSettings`. Switching must not recompute scientific
  results or reset tabs, selections, splitters, workers, or window geometry.

The native `QTabBar` base and native tab outer frame are not drawn. The D1 pane
border and selected-tab accent underline remain visible.
