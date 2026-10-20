from __future__ import annotations

from typing import Any

from PyQt5.QtCore import Qt, QRectF, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen, QBrush, QFontDatabase
from PyQt5.QtWidgets import QToolTip, QWidget

from split_probe_designer.ui.widgets.results_minimap_contract import (
    annotation_color_hex,
    annotation_label_rect,
    annotation_label_fits,
    candidate_summary_text,
    minimap_scale_length,
)


class ResultsMinimapWidget(QWidget):
    candidateClicked = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []
        self._selected_candidate_id: str = ""
        self._selected_target_id: str = ""
        self._selected_target_display: str = ""
        self._selected_target_length: int = 0
        self._annotations: list[dict[str, Any]] = []
        self._checked_candidate_ids: set[str] = set()
        self._hit_regions: list[tuple[QRectF, str]] = []
        self.setMinimumHeight(92)
        self.setMouseTracking(True)

    def set_rows(
        self,
        rows: list[dict[str, Any]],
        *,
        selected_candidate_id: str = "",
        selected_target_id: str = "",
        selected_target_display: str = "",
        selected_target_length: int = 0,
        checked_candidate_ids: list[str] | set[str] | tuple[str, ...] | None = None,
        annotations: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None,
    ) -> None:
        self._rows = list(rows or [])
        self._selected_candidate_id = str(selected_candidate_id or "")
        self._selected_target_id = str(selected_target_id or "")
        self._selected_target_display = str(selected_target_display or self._selected_target_id or "")
        try:
            self._selected_target_length = max(0, int(selected_target_length or 0))
        except Exception:
            self._selected_target_length = 0

        checked_ids = checked_candidate_ids or ()
        self._checked_candidate_ids = {
            str(v or "").strip()
            for v in checked_ids
            if str(v or "").strip()
        }
        self._annotations = [dict(row or {}) for row in (annotations or [])]
        self.update()

    def _annotation_colors(self, annotation_type: str) -> tuple[QColor, QColor]:
        fill_hex, text_hex = annotation_color_hex(annotation_type)
        return QColor(fill_hex), QColor(text_hex)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), self.palette().base())
        margin = 12
        header_y = 14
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

        scale_length = minimap_scale_length(
            selected_target_length=self._selected_target_length,
            max_tile_end=max_end,
        )
        base_y = max(20, int((self.height() - band_h) / 2.0) - 6)
        target_bar = QRectF(margin, base_y, width, band_h)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawRoundedRect(target_bar, 3, 3)

        sorted_annotations = sorted(
            self._annotations,
            key=lambda row: int(row.get("sort_order") or 0),
        )
        annotation_label_specs: list[tuple[QRectF, str, QColor]] = []
        for annotation in sorted_annotations:
            try:
                s = max(1, int(annotation.get("start_1based") or 0))
                e = min(scale_length, int(annotation.get("end_1based") or 0))
            except Exception:
                continue
            if e < s:
                continue
            x0 = margin + ((s - 1) / scale_length) * width
            x1 = margin + (e / scale_length) * width
            fill, text_color = self._annotation_colors(str(annotation.get("annotation_type") or ""))
            rect = QRectF(x0, base_y, max(1, x1 - x0), band_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(fill))
            painter.drawRect(rect.intersected(target_bar))
            label = str(annotation.get("label") or annotation.get("annotation_type") or "").strip()
            if label:
                annotation_label_specs.append((rect, label, text_color))

        painter.setPen(QPen(QColor("#666666"), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(target_bar, 3, 3)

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
                overlap = any(not (e < ls or s > le) for ls, le in lanes[lane_idx])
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

            x0 = margin + ((s - 1) / scale_length) * width
            x1 = margin + (e / scale_length) * width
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

        label_font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        label_font.setPointSize(7)
        painter.setFont(label_font)
        label_metrics = painter.fontMetrics()
        for rect, label, text_color in annotation_label_specs:
            label_width = label_metrics.horizontalAdvance(label)
            if not annotation_label_fits(
                label_width=label_width,
                interval_width=rect.width(),
            ):
                continue
            label_x, label_y, label_w, label_h = annotation_label_rect(
                interval_x0=rect.left(),
                interval_x1=rect.right(),
                bar_y=target_bar.top(),
                label_width=label_width,
                label_height=label_metrics.height(),
            )
            painter.setPen(text_color)
            painter.drawText(QRectF(label_x, label_y, label_w, label_h), Qt.AlignCenter, label)

        painter.setPen(self.palette().text().color())
        title_font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        title_font.setPointSize(11)
        painter.setFont(title_font)
        target_label = self._selected_target_display or self._selected_target_id or "N/A"
        label = f"Target: {target_label}   Length~{scale_length} nt   Rows: {len(rows)}"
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

    def _record_for_candidate(self, candidate_id: str) -> dict[str, Any]:
        candidate_id = str(candidate_id or "").strip()
        for row in self._rows:
            if str(row.get("candidate_id") or "").strip() == candidate_id:
                return dict(row)
        return {}

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.localPos() if hasattr(event, "localPos") else event.pos()
        for rect, candidate_id in reversed(self._hit_regions):
            if not rect.contains(pos):
                continue
            record = self._record_for_candidate(candidate_id)
            QToolTip.showText(event.globalPos(), candidate_summary_text(record), self)
            event.accept()
            return
        QToolTip.hideText()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        QToolTip.hideText()
        super().leaveEvent(event)
