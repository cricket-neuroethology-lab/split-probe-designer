from __future__ import annotations

from typing import Any

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import QWidget


# [P0108] begin
class ResultsBaseViewerWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._payload: dict[str, Any] = {}
        # [P1B_VIEWER_SPACING] begin: keep the base viewer tall enough for content but trim dead space
        self.setMinimumHeight(276)
        self.setMinimumWidth(self._content_minimum_width())
        # [P1B_VIEWER_SPACING] end

    def set_payload(self, payload: dict[str, Any] | None) -> None:
        self._payload = dict(payload or {})
        self.setMinimumWidth(self._content_minimum_width())
        self.updateGeometry()
        self.update()

    @staticmethod
    def _viewer_font() -> QFont:
        font = QFont("Menlo")
        font.setStyleHint(QFont.TypeWriter)
        font.setPointSize(11)
        return font

    def _content_minimum_width(self) -> int:
        """Return the actual horizontal paint extent for the current payload."""
        if not self._payload:
            return 640

        metrics = QFontMetrics(self._viewer_font())
        char_w = max(8, metrics.horizontalAdvance("A"))
        margin_x = 12
        x_seq0 = margin_x + 92
        payload = self._payload

        candidate_id = str(payload.get("candidate_id") or "N/A")
        rank = str(payload.get("final_rank_display") or "").strip()
        target_display = str(payload.get("target_display") or payload.get("target_id") or "N/A")
        target_start = int(payload.get("target_window_start_1based") or 1)
        target_seq = str(payload.get("target_window_seq_rna") or "")
        target_end = int(payload.get("target_window_end_1based") or max(1, len(target_seq)))
        header_parts = [f"Candidate: {candidate_id}"]
        if rank:
            header_parts.append(f"Rank: {rank}")
        header_parts.extend((f"Target: {target_display}", f"Window: {target_start}-{target_end}"))

        p1_arm = str(payload.get("p1_arm_seq_dna") or "")
        p2_arm = str(payload.get("p2_arm_seq_dna") or "")
        p1_expected = self._dna_reverse_complement(
            self._rna_to_dna(target_seq)[
                max(0, int(payload.get("p1_arm_target_start") or target_start) - target_start):
                max(0, int(payload.get("p1_arm_target_end") or target_start) - target_start + 1)
            ]
        )
        p2_expected = self._dna_reverse_complement(
            self._rna_to_dna(target_seq)[
                max(0, int(payload.get("p2_arm_target_start") or target_start) - target_start):
                max(0, int(payload.get("p2_arm_target_end") or target_start) - target_start + 1)
            ]
        )
        adapter_name, adaptor_5p, adaptor_3p = self._resolve_adapter_legend_details()
        legend = (
            "Purple: gap   Blue/Red: target-complementary arms   Orange: spacer   "
            f"Green: adaptor ({adapter_name}; 5'={adaptor_5p}, 3'={adaptor_3p})"
        )

        pixel_extents = [
            margin_x + metrics.horizontalAdvance("   ".join(header_parts)) + margin_x,
            x_seq0 + (len(target_seq) + 6) * char_w + margin_x,
            x_seq0 + metrics.horizontalAdvance(f"P1 expected={p1_expected}  actual={p1_arm}  MISMATCH") + margin_x,
            x_seq0 + metrics.horizontalAdvance(f"P2 expected={p2_expected}  actual={p2_arm}  MISMATCH") + margin_x,
            margin_x + metrics.horizontalAdvance(legend) + margin_x,
        ]
        return max(640, *pixel_extents)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._content_minimum_width(), max(276, super().sizeHint().height()))

    def _resolve_adapter_legend_details(self) -> tuple[str, str, str]:
        payload = self._payload or {}

        adapter_name = (
            str(payload.get("selected_adaptor_pair_name") or "").strip()
            or str(payload.get("selected_adaptor_pair_id") or "").strip()
            or str(payload.get("adapter_library_id") or "").strip()
            or "Unknown"
        )
        adaptor_5p = str(payload.get("adaptor_5p_asset_id") or "").strip() or "Unknown"
        adaptor_3p = str(payload.get("adaptor_3p_asset_id") or "").strip() or "Unknown"
        return adapter_name, adaptor_5p, adaptor_3p

    def _draw_legend_segments(self, painter: QPainter, x: int, y: int, segments: list[tuple[str, QColor]]) -> None:
        default_pen = painter.pen()
        current_x = x
        metrics = painter.fontMetrics()

        for text_part, color in segments:
            pen = painter.pen()
            pen.setColor(color)
            painter.setPen(pen)
            painter.drawText(current_x, y, text_part)
            current_x += metrics.horizontalAdvance(text_part)

        painter.setPen(default_pen)

    @staticmethod
    def _dna_complement(seq: str) -> str:
        return str(seq or "").translate(str.maketrans("ATGCatgc", "TACGtacg"))

    @classmethod
    def _dna_reverse_complement(cls, seq: str) -> str:
        return cls._dna_complement(seq)[::-1]

    @staticmethod
    def _reverse_for_display(seq: str) -> str:
        return str(seq or "")[::-1]

    @staticmethod
    def _rna_to_dna(seq: str) -> str:
        return str(seq or "").upper().replace("U", "T")

    @staticmethod
    def _pairing_marks(dna_seq: str, expected_seq: str) -> str:
        max_len = min(len(dna_seq), len(expected_seq))
        return "".join("|" if dna_seq[i] == expected_seq[i] else "x" for i in range(max_len))

    @staticmethod
    def _draw_text(painter: QPainter, x: int, y: int, text: str, color: QColor) -> int:
        painter.setPen(color)
        painter.drawText(x, y, text)
        return x + painter.fontMetrics().horizontalAdvance(text)

    def _draw_sequence_cells(
        self,
        painter: QPainter,
        x: int,
        y: int,
        seq: str,
        color: QColor,
        char_w: int,
    ) -> int:
        cursor = x
        painter.setPen(color)
        for base in seq:
            painter.drawText(cursor, y, base)
            cursor += char_w
        return cursor

    def paint_to(self, painter: QPainter) -> None:
        # [P7_PAINT_TO] begin: shared drawing path for widget paint and future SVG export
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), self.palette().base())
        if not self._payload:
            painter.setPen(self.palette().text().color())
            painter.drawText(self.rect(), Qt.AlignCenter, "No base viewer payload")
            return

        mono = self._viewer_font()
        painter.setFont(mono)
        fm = painter.fontMetrics()
        char_w = max(8, fm.horizontalAdvance("A"))
        line_h = fm.height() + 8

        margin_x = 12
        label_w = 92
        x_seq0 = margin_x + label_w
        y0 = 24

        candidate_id = str(self._payload.get("candidate_id") or "")
        final_rank_display = str(self._payload.get("final_rank_display") or "").strip()
        target_display = str(self._payload.get("target_display") or self._payload.get("target_id") or "")
        target_id = str(self._payload.get("target_id") or "")
        target_seq_rna = str(self._payload.get("target_window_seq_rna") or "")
        target_seq_dna = self._rna_to_dna(target_seq_rna)
        target_start = int(self._payload.get("target_window_start_1based") or 1)
        target_end = int(self._payload.get("target_window_end_1based") or max(1, len(target_seq_rna)))

        p1_arm = str(self._payload.get("p1_arm_seq_dna") or "").upper().replace("U", "T")
        p1_spacer = str(self._payload.get("p1_spacer_seq_dna") or "").lower().replace("u", "t")
        p1_adapter = str(self._payload.get("p1_adapter_seq_dna") or "").upper().replace("U", "T")

        p2_arm = str(self._payload.get("p2_arm_seq_dna") or "").upper().replace("U", "T")
        p2_spacer = str(self._payload.get("p2_spacer_seq_dna") or "").lower().replace("u", "t")
        p2_adapter = str(self._payload.get("p2_adapter_seq_dna") or "").upper().replace("U", "T")

        p1_start = int(self._payload.get("p1_arm_target_start") or target_start)
        p1_end = int(self._payload.get("p1_arm_target_end") or p1_start)
        p2_start = int(self._payload.get("p2_arm_target_start") or target_start)
        p2_end = int(self._payload.get("p2_arm_target_end") or p2_start)

        painter.setPen(self.palette().text().color())
        # [P1A_TARGET_RANK] begin: viewer header shows rank and target display name
        header_parts = [f"Candidate: {candidate_id or 'N/A'}"]
        if final_rank_display:
            header_parts.append(f"Rank: {final_rank_display}")
        header_parts.append(f"Target: {target_display or 'N/A'}")
        header_parts.append(f"Window: {target_start}-{target_end}")
        painter.drawText(
            margin_x,
            y0,
            "   ".join(header_parts),
        )
        # [P1A_TARGET_RANK] end

        def nt_x(seq_start_1based: int) -> int:
            offset = max(0, seq_start_1based - target_start)
            return x_seq0 + 3 * char_w + offset * char_w

        p1_rel0 = max(0, p1_start - target_start)
        p1_rel1 = min(len(target_seq_dna), p1_end - target_start + 1)
        p2_rel0 = max(0, p2_start - target_start)
        p2_rel1 = min(len(target_seq_dna), p2_end - target_start + 1)

        p1_bound_mrna_dna = target_seq_dna[p1_rel0:p1_rel1]
        p2_bound_mrna_dna = target_seq_dna[p2_rel0:p2_rel1]

        p1_expected = self._dna_reverse_complement(p1_bound_mrna_dna)
        p2_expected = self._dna_reverse_complement(p2_bound_mrna_dna)
        p1_ok = p1_expected == p1_arm
        p2_ok = p2_expected == p2_arm

        gap_start = p1_end + 1
        gap_end = p2_start - 1

        p1_arm_disp = self._reverse_for_display(p1_arm)
        p1_spacer_disp = self._reverse_for_display(p1_spacer).lower()
        p1_adapter_disp = self._reverse_for_display(p1_adapter)

        p2_arm_disp = self._reverse_for_display(p2_arm)
        p2_spacer_disp = self._reverse_for_display(p2_spacer).lower()
        p2_adapter_disp = self._reverse_for_display(p2_adapter)
        _, adaptor_5p, adaptor_3p = self._resolve_adapter_legend_details()

        p1_display_expected = self._dna_complement(p1_bound_mrna_dna)
        p2_display_expected = self._dna_complement(p2_bound_mrna_dna)
        p1_marks = self._pairing_marks(p1_arm_disp, p1_display_expected)
        p2_marks = self._pairing_marks(p2_arm_disp, p2_display_expected)

        y_p1_split = y0 + line_h * 2
        y_p1 = y0 + line_h * 3
        y_p1_marks = y0 + line_h * 4
        y_rna = y0 + line_h * 5
        y_p2_marks = y0 + line_h * 6
        y_p2 = y0 + line_h * 7
        y_p2_split = y0 + line_h * 8
        # [P1B_VIEWER_SPACING] begin: tighten lower layout while keeping validation readable
        y_val = y0 + line_h * 9 + 6
        y_legend = y_val + line_h * 2 + 2
        y_band_bottom = y_rna + 6
        # [P1B_VIEWER_SPACING] end

        # P1 DNA row
        painter.setPen(self.palette().text().color())
        painter.drawText(margin_x, y_p1, "P1 DNA")
        x_p1_arm = nt_x(p1_start) - len("3'-") * char_w
        x = x_p1_arm
        x = self._draw_sequence_cells(painter, x, y_p1, "3'-", QColor("#333333"), char_w)
        x_p1_arm_seq = x
        p1_arm_right = self._draw_sequence_cells(painter, x, y_p1, p1_arm_disp, QColor("#005BBB"), char_w)

        x = p1_arm_right
        if p1_spacer_disp:
            # probe-adjacent spacer base for P1 is the FIRST displayed base,
            # because the spacer is drawn to the right of the arm.
            x = self._draw_sequence_cells(
                painter, x, y_p1_split + (line_h // 2), p1_spacer_disp[0], QColor("#E67E22"), char_w
            )
            if len(p1_spacer_disp) > 1:
                x = self._draw_sequence_cells(painter, x, y_p1_split, p1_spacer_disp[1:], QColor("#E67E22"), char_w)
        if p1_adapter_disp:
            x = self._draw_sequence_cells(painter, x, y_p1_split, p1_adapter_disp, QColor("#2E8B57"), char_w)
            self._draw_text(
                painter,
                x + (3 * char_w),
                y_p1_split - 12,
                f"5' adaptor: {adaptor_5p}",
                QColor("#1f5f3a"),
            )
        self._draw_text(painter, x, y_p1_split, "-5'", QColor("#333333"))

        self._draw_sequence_cells(painter, x_p1_arm_seq, y_p1_marks, p1_marks, QColor("#666666"), char_w)

        # mRNA row
        painter.setPen(self.palette().text().color())
        painter.drawText(margin_x, y_rna, "mRNA")
        x_rna = x_seq0
        x_rna = self._draw_sequence_cells(painter, x_rna, y_rna, "5'-", QColor("#333333"), char_w)
        self._draw_sequence_cells(painter, x_rna, y_rna, target_seq_rna, QColor("#222222"), char_w)
        self._draw_sequence_cells(
            painter,
            x_rna + len(target_seq_rna) * char_w,
            y_rna,
            "-3'",
            QColor("#333333"),
            char_w,
        )

        # gap band only
        if gap_start <= gap_end:
            gap_x0 = nt_x(gap_start)
            gap_x1 = gap_x0 + max(0, gap_end - gap_start + 1) * char_w
            painter.setPen(QPen(QColor("#8E44AD"), 5))
            painter.drawLine(gap_x0, y_band_bottom, gap_x1, y_band_bottom)
            painter.setPen(QColor("#8E44AD"))
            painter.drawText(gap_x0, y_band_bottom + line_h - 2, "gap")

        # bound-region underlines
        painter.setPen(QPen(QColor("#005BBB"), 2))
        if p1_bound_mrna_dna:
            ux0 = x_p1_arm_seq
            ux1 = ux0 + len(p1_bound_mrna_dna) * char_w
            painter.drawLine(ux0, y_rna + 3, ux1, y_rna + 3)

        painter.setPen(QPen(QColor("#C0392B"), 2))
        if p2_bound_mrna_dna:
            ux0 = nt_x(p2_start)
            ux1 = ux0 + len(p2_bound_mrna_dna) * char_w
            painter.drawLine(ux0, y_rna + 7, ux1, y_rna + 7)

        # P2 pairing marks
        self._draw_sequence_cells(painter, nt_x(p2_start), y_p2_marks, p2_marks, QColor("#666666"), char_w)

        # P2 DNA row
        painter.setPen(self.palette().text().color())
        painter.drawText(margin_x, y_p2, "P2 DNA")
        x_p2 = nt_x(p2_start)
        x = x_p2
        x_p2_arm_seq = x
        x = self._draw_sequence_cells(painter, x, y_p2, p2_arm_disp, QColor("#C0392B"), char_w)
        self._draw_text(painter, x, y_p2, "-5'", QColor("#333333"))

        split_text_width = (len("3'-") + len(p2_adapter_disp) + len(p2_spacer_disp)) * char_w
        x_left = x_p2_arm_seq - split_text_width
        x = x_left
        label_3p = f"3' adaptor: {adaptor_3p}"
        label_3p_x = x_left - painter.fontMetrics().horizontalAdvance(label_3p) - char_w
        self._draw_text(
            painter,
            label_3p_x,
            y_p2_split - 8,
            label_3p,
            QColor("#1f5f3a"),
        )
        x = self._draw_text(painter, x, y_p2_split, "3'-", QColor("#333333"))
        if p2_adapter_disp:
            x = self._draw_sequence_cells(painter, x, y_p2_split, p2_adapter_disp, QColor("#2E8B57"), char_w)
        if p2_spacer_disp:
            if len(p2_spacer_disp) > 1:
                x = self._draw_sequence_cells(painter, x, y_p2_split, p2_spacer_disp[:-1], QColor("#E67E22"), char_w)
            self._draw_sequence_cells(painter, x, y_p2_split - (line_h // 2), p2_spacer_disp[-1], QColor("#E67E22"), char_w)

        # long thin pairing-guide lines removed

        # validation strip
        painter.setPen(QPen(QColor("#BBBBBB"), 1))
        # [P1B_VIEWER_SPACING] begin: add clearer gap between divider and validation heading
        validation_rule_y = y_val - line_h + 4
        legend_rule_y = y_legend + line_h - 2
        painter.drawLine(margin_x, validation_rule_y, self.width() - margin_x, validation_rule_y)
        # [P1B_VIEWER_SPACING] end

        painter.setPen(self.palette().text().color())
        painter.drawText(margin_x, y_val, "Validation")
        val_color_p1 = QColor("#2E8B57") if p1_ok else QColor("#C0392B")
        val_color_p2 = QColor("#2E8B57") if p2_ok else QColor("#C0392B")

        painter.setPen(val_color_p1)
        painter.drawText(
            x_seq0,
            y_val,
            f"P1 expected={p1_expected}  actual={p1_arm}  {'OK' if p1_ok else 'MISMATCH'}",
        )
        painter.setPen(val_color_p2)
        painter.drawText(
            x_seq0,
            y_val + line_h,
            f"P2 expected={p2_expected}  actual={p2_arm}  {'OK' if p2_ok else 'MISMATCH'}",
        )

        painter.setPen(self.palette().text().color())
        adapter_name, adaptor_5p, adaptor_3p = self._resolve_adapter_legend_details()
        legend_segments = [
            ("Purple", QColor("#800080")),
            (": gap   ", painter.pen().color()),
            ("Blue", QColor("#1f5fbf")),
            ("/", painter.pen().color()),
            ("Red", QColor("#c43c3c")),
            (": target-complementary arms   ", painter.pen().color()),
            ("Orange", QColor("#d17a00")),
            (": spacer   ", painter.pen().color()),
            ("Green", QColor("#2E8B57")),
            (f": adaptor ({adapter_name}; 5'={adaptor_5p}, 3'={adaptor_3p})", painter.pen().color()),
        ]
        self._draw_legend_segments(painter, margin_x, y_legend, legend_segments)
# [P0108] end
        # [P7_PAINT_TO] end

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        self.paint_to(painter)
