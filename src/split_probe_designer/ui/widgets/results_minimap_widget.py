from __future__ import annotations

from typing import Any

from PyQt5.QtCore import Qt, QRectF, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen, QBrush, QFontDatabase
from PyQt5.QtWidgets import QWidget


class ResultsMinimapWidget(QWidget):
    candidateClicked = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []
        self._selected_candidate_id: str = ""
        self._selected_target_id: str = ""
        self._selected_target_display: str = ""
        self._checked_candidate_ids: set[str] = set()
        self._hit_regions: list[tuple[QRectF, str]] = []
        self.setMinimumHeight(92)
    def set_rows(
        self,
        rows: list[dict[str, Any]],
        *,
        selected_candidate_id: str = "",
        selected_target_id: str = "",
        selected_target_display: str = "",
        checked_candidate_ids: list[str] | set[str] | tuple[str, ...] | None = None,
    ) -> None:
        self._rows = list(rows or [])
        self._selected_candidate_id = str(selected_candidate_id or "")
        self._selected_target_id = str(selected_target_id or "")
        self._selected_target_display = str(selected_target_display or self._selected_target_id or "")

        checked_ids = checked_candidate_ids or ()
        self._checked_candidate_ids = {
            str(v or "").strip()
            for v in checked_ids
            if str(v or "").strip()
        }
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), self.palette().base())
        margin = 12
        header_y = 24
        lane_h = 12
        lane_gap = 5
        band_h = 8
        width = max(40, self.width() - margin * 2)
        rows = (
            [r for r in self._rows if str(r.get("target_id") or "") == self._selected_target_id]
            if self._selected_target_id
            else list(self._rows)
        )

        self._hit_regions = []

        if not rows:
            painter.setPen(self.palette().text().color())
            painter.drawText(self.rect(), Qt.AlignCenter, "No minimap data")
            return

        max_end = 0
        for row in rows:
            tile_end = row.get("tile_end_1based")
            try:
                max_end = max(max_end, int(tile_end or 0))
            except Exception:
                continue
        max_end = max(max_end, 1)
        base_y = max(20, int((self.height() - band_h) / 2.0) - 6)
        painter.setPen(QPen(QColor("#666666"), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(margin, base_y, width, band_h), 3, 3)

        lanes: list[list[tuple[int, int]]] = []
        assignments: list[int] = []

        for row in rows:
            try:
                s = int(row.get("tile_start_1based") or 0)
                e = int(row.get("tile_end_1based") or 0)
            except Exception:
                s, e = 0, 0

            lane_idx = 0
            placed = False
            while lane_idx < len(lanes):
                overlap = any(not (e <= ls or s >= le) for ls, le in lanes[lane_idx])
                if not overlap:
                    lanes[lane_idx].append((s, e))
                    assignments.append(lane_idx)
                    placed = True
                    break
                lane_idx += 1

            if not placed:
                lanes.append([(s, e)])
                assignments.append(len(lanes) - 1)

        for row, lane_idx in zip(rows, assignments):
            try:
                s = int(row.get("tile_start_1based") or 0)
                e = int(row.get("tile_end_1based") or 0)
            except Exception:
                continue

            x0 = margin + ((s - 1) / max_end) * width
            x1 = margin + (e / max_end) * width
            y = base_y + band_h + lane_gap + lane_idx * (lane_h + lane_gap)

            candidate_id = str(row.get("candidate_id") or "")
            is_selected = candidate_id == self._selected_candidate_id
            is_checked = candidate_id in self._checked_candidate_ids

            fill = QColor("#B9D7F5")
            edge = QColor("#7AA8D9")
            edge_width = 1.2

            if is_checked:
                fill = QColor("#4A90E2")
                edge = QColor("#2C5E91")
                edge_width = 2.2

            if is_selected:
                edge = QColor.fromRgbF(0.342, 0.657, 0.463)
                edge_width = max(edge_width, 2.6)

            rect = QRectF(x0, y, max(2, x1 - x0), lane_h)
            painter.setPen(QPen(edge, edge_width))
            painter.setBrush(QBrush(fill))
            painter.drawRoundedRect(rect, 3, 3)

            if candidate_id:
                self._hit_regions.append((QRectF(rect), candidate_id))

        painter.setPen(self.palette().text().color())
        title_font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        title_font.setPointSize(11)
        painter.setFont(title_font)
        target_label = self._selected_target_display or self._selected_target_id or "N/A"
        label = f"Target: {target_label}   Length~{max_end} nt   Rows: {len(rows)}"
        painter.drawText(margin, header_y, label)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            pos = event.localPos() if hasattr(event, "localPos") else event.pos()
            for rect, candidate_id in reversed(self._hit_regions):
                if rect.contains(pos):
                    self.candidateClicked.emit(candidate_id)
                    event.accept()
                    return
        super().mousePressEvent(event)
