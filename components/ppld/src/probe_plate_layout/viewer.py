"""Read-only circular plate presentation built from validated assignments."""
from dataclasses import dataclass
from hashlib import sha256

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PyQt6.QtWidgets import QAbstractItemView, QApplication, QWidget

from .models import ContractError
from .placement import validate_geometry
from .domain_palettes import PLATE_TARGET_COLORS, plate_display_palette


ROWS = "ABCDEFGH"
# Okabe-Ito inspired colors, extended with high-contrast categorical colors.
TARGET_PALETTE = PLATE_TARGET_COLORS


@dataclass(frozen=True)
class BlockSegment:
    source_id: str
    target: str
    fixed_block: int
    start: int
    end: int


def source_target_color(source_id, target):
    """Return a deterministic color for a source-scoped target identity."""
    digest = sha256((source_id + "\0" + target).encode("utf-8")).digest()
    return QColor(TARGET_PALETTE[int.from_bytes(digest[:4], "big") % len(TARGET_PALETTE)])


def block_segments(assignments, orientation):
    """Find contiguous target portions from actual occupied pair coordinates."""
    if orientation not in {"Horizontal", "Vertical"}:
        raise ContractError("Invalid viewer orientation")
    occupied = {}
    for assignment in assignments:
        if assignment.side not in {"P1", "P2"}:
            raise ContractError("Invalid P1/P2 marker in viewer assignment")
        row, col = ROWS.find(assignment.well[0]), int(assignment.well[1:]) - 1
        if row < 0 or col not in range(12):
            raise ContractError("Invalid viewer well coordinate")
        fixed, position = (row // 2, col) if orientation == "Horizontal" else (col // 2, row)
        occupied.setdefault((assignment.source_id, assignment.target, fixed), set()).add(position)
    result = []
    for (source_id, target, fixed), positions in sorted(occupied.items(), key=lambda item: (item[0][2], min(item[1]), item[0][0], item[0][1])):
        start = previous = min(positions)
        for position in sorted(positions)[1:]:
            if position != previous + 1:
                result.append(BlockSegment(source_id, target, fixed, start, previous))
                start = position
            previous = position
        result.append(BlockSegment(source_id, target, fixed, start, previous))
    return tuple(sorted(result, key=lambda segment: (segment.fixed_block, segment.start, segment.end,
                                                      segment.source_id, segment.target)))


class PlateViewer(QWidget):
    """Responsive, non-editable 8x12 plate view with transient hover state."""
    cellClicked = pyqtSignal(int, int)
    hoverChanged = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(640, 330)
        self.setAccessibleName("Read-only circular 96-well plate viewer")
        self._plan = None
        self._plate = ""
        self._selected_source = None
        self._assignments = {}
        self._pair_wells = {}
        self._segments = ()
        self._color_map = {}
        self._hovered_well = None

    def editTriggers(self):
        return QAbstractItemView.EditTrigger.NoEditTriggers

    def dragDropMode(self):
        return QAbstractItemView.DragDropMode.NoDragDrop

    @property
    def hovered_well(self):
        return self._hovered_well

    @property
    def paired_well(self):
        assignment = self.assignment_at_well(self._hovered_well)
        if assignment is None:
            return None
        wells = self._pair_wells.get((assignment.source_id, assignment.candidate), ())
        return next((well for well in wells if well != self._hovered_well), None)

    @property
    def segments(self):
        return self._segments

    def assignment_at(self, row, col):
        if row not in range(8) or col not in range(12):
            return None
        return self._assignments.get(f"{ROWS[row]}{col + 1}")

    def assignment_at_well(self, well):
        return self._assignments.get(well) if well else None

    def set_layout(self, plan, plate, selected_source=None):
        if plan is not None:
            validate_geometry(plan)
        assignments = tuple(a for a in (plan.assignments if plan else ()) if a.plate == plate)
        by_well = {}
        pairs = {}
        for assignment in assignments:
            if assignment.well in by_well:
                raise ContractError("Duplicate well assignment in viewer")
            by_well[assignment.well] = assignment
            pairs.setdefault((assignment.source_id, assignment.candidate), []).append(assignment.well)
        if any(len(wells) != 2 for wells in pairs.values()):
            raise ContractError("Missing pair reference in viewer")
        self._plan = plan
        self._plate = plate
        self._selected_source = selected_source
        self._assignments = by_well
        self._pair_wells = {key: tuple(wells) for key, wells in pairs.items()}
        self._segments = block_segments(assignments, plan.policy.orientation) if plan else ()
        identities = sorted({(a.source_id, a.target) for a in plan.assignments}) if plan else []
        offset = int.from_bytes(sha256(b"PPLD-v0.2-target-palette").digest()[:2], "big") % len(TARGET_PALETTE)
        self._color_map = {}
        for index, identity in enumerate(identities):
            if index < len(TARGET_PALETTE):
                color = QColor(TARGET_PALETTE[(index + offset) % len(TARGET_PALETTE)])
            else:
                color = QColor.fromHsl((index * 137 + offset * 23) % 360, 175, 115 + (index % 3) * 18)
            self._color_map[identity] = color
        self.clear_hover()
        self.update()

    def color_for(self, source_id, target):
        return QColor(self._color_map.get((source_id, target), source_target_color(source_id, target)))

    def display_color_for(self, source_id, target):
        color = self.color_for(source_id, target)
        if self.palette().color(self.palette().ColorRole.Base).lightness() < 100 and color.lightness() < 150:
            color = color.lighter(165)
        return color

    def display_palette(self):
        app = QApplication.instance()
        mode = app.property("ppldInterfaceTheme") if app else "light"
        return plate_display_palette(mode)

    def clear_hover(self):
        if self._hovered_well is not None:
            self._hovered_well = None
            self.setToolTip("")
            self.hoverChanged.emit(None)
        self.update()

    def _geometry(self):
        left, top, right, bottom = 36.0, 34.0, 10.0, 12.0
        width = max(1.0, (self.width() - left - right) / 12.0)
        height = max(1.0, (self.height() - top - bottom) / 8.0)
        radius = max(2.0, min(width, height) * 0.31)
        return left, top, width, height, radius

    def _center(self, row, col):
        left, top, width, height, _ = self._geometry()
        return QPointF(left + (col + 0.5) * width, top + (row + 0.5) * height)

    def _well_at_point(self, point):
        left, top, width, height, radius = self._geometry()
        col, row = int((point.x() - left) / width), int((point.y() - top) / height)
        if row not in range(8) or col not in range(12):
            return None
        center = self._center(row, col)
        if (point.x() - center.x()) ** 2 + (point.y() - center.y()) ** 2 > radius ** 2:
            return None
        return f"{ROWS[row]}{col + 1}"

    def _set_hover(self, well):
        if well == self._hovered_well:
            return
        self._hovered_well = well
        assignment = self.assignment_at_well(well)
        if assignment:
            self.setToolTip(f"{assignment.plate}/{assignment.well} · {assignment.target} · {assignment.side}\n{assignment.output_name}\n{assignment.sequence}")
        elif well:
            self.setToolTip(f"{self._plate}/{well} · Empty")
        else:
            self.setToolTip("")
        self.hoverChanged.emit(assignment if assignment else (self._plate, well) if well else None)
        self.update()

    def mouseMoveEvent(self, event):
        self._set_hover(self._well_at_point(event.position()))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._set_hover(None)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            well = self._well_at_point(event.position())
            if well:
                self.cellClicked.emit(ROWS.index(well[0]), int(well[1:]) - 1)
        super().mousePressEvent(event)

    def _segment_rect(self, segment):
        _, _, _, _, radius = self._geometry()
        if self._plan.policy.orientation == "Horizontal":
            first = self._center(segment.fixed_block * 2, segment.start)
            last = self._center(segment.fixed_block * 2 + 1, segment.end)
        else:
            first = self._center(segment.start, segment.fixed_block * 2)
            last = self._center(segment.end, segment.fixed_block * 2 + 1)
        return QRectF(first.x() - radius - 4, first.y() - radius - 4,
                      last.x() - first.x() + 2 * radius + 8,
                      last.y() - first.y() + 2 * radius + 8)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        text_color = palette.color(palette.ColorRole.WindowText)
        background = palette.color(palette.ColorRole.Base)
        painter.fillRect(self.rect(), background)
        left, top, width, height, radius = self._geometry()

        painter.setPen(text_color)
        for col in range(12):
            painter.drawText(QRectF(left + col * width, 2, width, top - 4), Qt.AlignmentFlag.AlignCenter, str(col + 1))
        for row in range(8):
            painter.drawText(QRectF(2, top + row * height, left - 6, height), Qt.AlignmentFlag.AlignCenter, ROWS[row])

        for segment in self._segments:
            color = self.display_color_for(segment.source_id, segment.target)
            selected = segment.source_id == self._selected_source
            painter.setPen(QPen(color, 4 if selected else 2, Qt.PenStyle.SolidLine))
            rect = self._segment_rect(segment)
            painter.drawRoundedRect(rect, 8, 8)
            metrics = QFontMetrics(painter.font())
            label_width = min(max(42, metrics.horizontalAdvance(segment.target) + 10), max(42, rect.width() - 12))
            label_rect = QRectF(rect.left() + 7, rect.top() - 8, label_width, 16)
            label = metrics.elidedText(segment.target, Qt.TextElideMode.ElideRight, int(label_rect.width() - 6))
            painter.fillRect(label_rect, background)
            painter.setPen(color)
            painter.drawText(label_rect.adjusted(3, 0, -3, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)

        paired = self.paired_well
        display = self.display_palette()
        for row in range(8):
            for col in range(12):
                well = f"{ROWS[row]}{col + 1}"
                assignment = self._assignments.get(well)
                center = self._center(row, col)
                circle = QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2)
                if assignment:
                    color = self.display_color_for(assignment.source_id, assignment.target)
                    if self._selected_source and assignment.source_id != self._selected_source:
                        fill = QColor(color)
                        fill.setAlpha(55)
                    else:
                        fill = QColor(color)
                        fill.setAlpha(175)
                    pen = QPen(color.darker(145), 2)
                    if well == paired:
                        pen = QPen(QColor(display["pair_outline"]), 3, Qt.PenStyle.DashLine)
                    if well == self._hovered_well:
                        pen = QPen(QColor(display["hover_outline"]), 4)
                    painter.setBrush(fill)
                    painter.setPen(pen)
                    painter.drawEllipse(circle)
                    painter.setPen(QColor(display["well_text_light"] if color.lightness() < 145 else display["well_text_dark"]))
                    painter.drawText(circle, Qt.AlignmentFlag.AlignCenter, "1" if assignment.side == "P1" else "2")
                else:
                    painter.setBrush(QColor(display["empty"]))
                    painter.setPen(QPen(QColor(display["empty_border"]), 2 if well == self._hovered_well else 1))
                    painter.drawEllipse(circle)
