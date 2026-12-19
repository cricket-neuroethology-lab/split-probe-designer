"""Independent PyQt6 application; widgets render immutable core plans only."""
import json
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path
from PyQt6.QtCore import Qt, QAbstractTableModel, QModelIndex, QMimeData, QSettings, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTableView, QAbstractItemView, QPushButton, QLabel,
    QComboBox, QSplitter, QPlainTextEdit, QFileDialog, QMessageBox, QDialog,
    QGridLayout, QSizePolicy,
    QDialogButtonBox, QFormLayout, QCheckBox, QLineEdit, QInputDialog,
    QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView)
from .models import ContractError, ExportPlan, NamingPolicy
from .session import Session, DuplicateImport
from .history import HistorySchemaError, HistoryStore, default_history_path
from .naming import output_name
from .viewer import PlateViewer
from .design_system import CollapsibleCard, apply_design_system, install_theme_menu

MIME = 'application/x-ppld-source-ids-v1'
COLUMNS = ['Order', 'FASTA File', 'Target Label', 'Complete Pairs', 'Sequences', 'Assigned Plates',
           'Spanning Policy', 'Naming Policy', 'Validation Status']


class SourceTableModel(QAbstractTableModel):
    reordered = pyqtSignal()

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.session.sources)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return COLUMNS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.session.sources):
            return None
        source = self.session.sources[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return source.instance_id
        if role == Qt.ItemDataRole.ToolTipRole:
            return source.path + ('\n' + self.session.error if self.session.error else '')
        if role == Qt.ItemDataRole.DisplayRole:
            option = self.session.overrides.get(source.instance_id)
            labels = list(dict.fromkeys(r.target for r in source.records))
            plates = list(dict.fromkeys(a.plate for a in self.session.plan.assignments if a.source_id == source.instance_id)) if self.session.plan else []
            values = [index.row() + 1, Path(source.path).name, labels[0] if len(labels) == 1 else 'Multiple',
                      len(source.pairs), len(source.records), ', '.join(plates) or 'Unassigned',
                      option.spanning if option and option.spanning else 'Global (' + self.session.policy.spanning + ')',
                      'Override' if option and option.naming else 'Global', 'Valid' if self.session.plan else self.session.error]
            return values[index.column()]
        return None

    def flags(self, index):
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsDropEnabled
        return base | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled if index.isValid() else base

    def mimeTypes(self):
        return [MIME]

    def mimeData(self, indexes):
        mime = QMimeData()
        ids = [self.session.sources[row].instance_id for row in sorted({i.row() for i in indexes})]
        mime.setData(MIME, json.dumps(ids).encode())
        return mime

    def supportedDropActions(self):
        return Qt.DropAction.MoveAction

    def dropMimeData(self, data, action, row, column, parent):
        if action != Qt.DropAction.MoveAction or not data.hasFormat(MIME) or data.hasUrls():
            return False
        try:
            ids = json.loads(bytes(data.data(MIME)))
            current = [s.instance_id for s in self.session.sources]
            if not isinstance(ids, list) or len(ids) != 1 or ids[0] not in current:
                return False
            source = current.index(ids[0])
            target = row if row >= 0 else parent.row() if parent.isValid() else len(current)
            return self.moveRows(QModelIndex(), source, 1, QModelIndex(), target)
        except (ValueError, TypeError):
            return False

    def moveRows(self, source_parent, source_row, count, dest_parent, dest_child):
        n = len(self.session.sources)
        if source_parent.isValid() or dest_parent.isValid() or count != 1 or not 0 <= source_row < n or not 0 <= dest_child <= n or dest_child in {source_row, source_row + 1}:
            return False
        if not self.beginMoveRows(source_parent, source_row, source_row, dest_parent, dest_child):
            return False
        order = [s.instance_id for s in self.session.sources]
        item = order.pop(source_row)
        order.insert(dest_child - 1 if dest_child > source_row else dest_child, item)
        self.session.reorder(order)
        self.endMoveRows()
        self.reordered.emit()
        return True

    def refresh(self):
        self.beginResetModel()
        self.endResetModel()


class SourceTable(QTableView):
    filesDropped = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and not event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls() and not event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        mime = event.mimeData()
        if mime.hasUrls():
            if mime.hasFormat(MIME):
                event.ignore()
                return
            paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
            if paths:
                self.filesDropped.emit(paths)
                event.acceptProposedAction()
            else:
                event.ignore()
        else:
            super().dropEvent(event)


class NamingDialog(QDialog):
    def __init__(self, policy, record=None, contract=None, *, override=False, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Per-FASTA naming' if override else 'Global naming')
        self.record, self.contract = record, contract
        form = QFormLayout(self)
        self.enabled_override = QCheckBox('Use per-FASTA override')
        self.enabled_override.setChecked(override)
        self.enabled_override.setVisible(override)
        form.addRow(self.enabled_override)
        self.original = QCheckBox('Preserve Original Name verbatim')
        self.original.setChecked(policy.preserve_original)
        form.addRow(self.original)
        self.fields = {}
        for field, label in [('include_target', 'target'), ('include_rank', 'rank'), ('include_candidate_id', 'candidate_id'),
                             ('include_tile', 'tile'), ('include_penalty', 'penalty'), ('include_adapter', 'adapter')]:
            control = QCheckBox(label)
            control.setChecked(getattr(policy, field))
            self.fields[field] = control
            form.addRow(control)
            control.toggled.connect(self.refresh_preview)
        arm = QCheckBox('arm — P1/P2 (required)')
        arm.setChecked(True)
        arm.setEnabled(False)
        form.addRow(arm)
        self.normalized = QCheckBox('Use normalized target name')
        self.normalized.setChecked(policy.use_normalized_target_name)
        self.target = QLineEdit(policy.normalized_target_name)
        self.prefix = QLineEdit(policy.prefix)
        form.addRow(self.normalized)
        form.addRow('Target name', self.target)
        form.addRow('Prefix', self.prefix)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(100)
        form.addRow('Output name preview', self.preview)
        self.available = QLabel('Unavailable metadata stays unavailable. Names do not affect well coordinates.')
        self.available.setWordWrap(True)
        form.addRow(self.available)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.original.toggled.connect(self.refresh_preview)
        self.normalized.toggled.connect(self.refresh_preview)
        self.target.textChanged.connect(self.refresh_preview)
        self.prefix.textChanged.connect(self.refresh_preview)
        self.refresh_preview()

    def policy(self):
        return NamingPolicy(preserve_original=self.original.isChecked(), **{k: v.isChecked() for k, v in self.fields.items()},
                            use_normalized_target_name=self.normalized.isChecked(), normalized_target_name=self.target.text(), prefix=self.prefix.text())

    def refresh_preview(self):
        # Initial checkbox population precedes preview creation.
        if not hasattr(self, 'preview'):
            return
        try:
            self.preview.setPlainText(output_name(self.record, self.policy(), self.contract) if self.record else 'Import a FASTA to preview its available metadata.')
        except ContractError as exc:
            self.preview.setPlainText('Invalid: ' + str(exc))


class StorageManagementDialog(QDialog):
    """Explicit storage controls kept away from the normal export path."""

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle('History Storage Management')
        self.resize(900, 520)
        outer = QVBoxLayout(self)
        self.metrics = QLabel()
        self.metrics.setWordWrap(True)
        outer.addWidget(self.metrics)
        self.kind = QComboBox()
        self.kind.addItems(['Deleted Layouts', 'Deleted Exports'])
        outer.addWidget(self.kind)
        self.items = QTableWidget(0, 4)
        self.items.setHorizontalHeaderLabels(['Deleted UTC', 'ID', 'Saved/Completed UTC', 'Reason'])
        self.items.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.items.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.items.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.items.horizontalHeader().setStretchLastSection(True)
        outer.addWidget(self.items, 1)
        actions = QHBoxLayout()
        self.restore_button = QPushButton('Restore')
        self.permanent_button = QPushButton('Permanently Delete…')
        self.compact_button = QPushButton('Compact Database…')
        self.close_button = QPushButton('Close')
        for button in (self.restore_button, self.permanent_button, self.compact_button):
            actions.addWidget(button)
        actions.addStretch()
        actions.addWidget(self.close_button)
        outer.addLayout(actions)
        self.kind.currentIndexChanged.connect(self.refresh)
        self.items.itemSelectionChanged.connect(self._selection_changed)
        self.restore_button.clicked.connect(self.restore_selected)
        self.permanent_button.clicked.connect(self.permanently_delete_selected)
        self.compact_button.clicked.connect(self.compact_database)
        self.close_button.clicked.connect(self.accept)
        self.refresh()

    def _entity(self):
        return 'LAYOUT' if self.kind.currentIndex() == 0 else 'EXPORT'

    def _selected_id(self):
        rows = self.items.selectionModel().selectedRows() if self.items.selectionModel() else []
        return rows[0].data(Qt.ItemDataRole.UserRole) if rows else None

    def _selection_changed(self):
        enabled = self._selected_id() is not None
        self.restore_button.setEnabled(enabled)
        self.permanent_button.setEnabled(enabled)

    def refresh(self, *args):
        values = self.store.storage_metrics()
        self.metrics.setText(
            f'Active layouts: {values["active_layouts"]} • Deleted layouts: {values["deleted_layouts"]} • '
            f'Active exports: {values["active_exports"]} • Deleted exports: {values["deleted_exports"]}\n'
            f'Database: {values["database_bytes"]} bytes • Pages: {values["page_count"]} • '
            f'Freelist: {values["freelist_pages"]} pages • Estimated reclaimable: '
            f'{values["estimated_reclaimable_bytes"]} bytes (estimate)')
        con = self.store._connect(readonly=True)
        try:
            if self._entity() == 'LAYOUT':
                rows = con.execute("SELECT deleted_at,layout_id,saved_at,deleted_reason FROM layouts WHERE visible=1 AND deleted_at IS NOT NULL ORDER BY deleted_at DESC").fetchall()
            else:
                rows = con.execute("SELECT deleted_at,export_id,completed_at,deleted_reason FROM exports WHERE state='COMPLETED' AND deleted_at IS NOT NULL ORDER BY deleted_at DESC").fetchall()
        finally:
            con.close()
        self.items.setRowCount(0)
        for index, row in enumerate(rows):
            self.items.insertRow(index)
            for column, value in enumerate(row):
                item = QTableWidgetItem(str(value or ''))
                item.setData(Qt.ItemDataRole.UserRole, row[1])
                self.items.setItem(index, column, item)
        self._selection_changed()

    def restore_selected(self):
        item_id = self._selected_id()
        if not item_id:
            return
        try:
            self.store.restore(self._entity(), item_id)
            self.refresh()
        except (ContractError, sqlite3.Error) as exc:
            QMessageBox.warning(self, 'Restore blocked', str(exc))

    def permanently_delete_selected(self):
        item_id = self._selected_id()
        if not item_id:
            return
        answer = QMessageBox.warning(
            self, 'Irreversible permanent deletion',
            'This permanently removes the selected database record. External export and backup files are not deleted. Continue?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.permanent_delete(self._entity(), item_id)
            self.refresh()
        except (ContractError, sqlite3.Error) as exc:
            QMessageBox.warning(self, 'Permanent deletion blocked', str(exc))

    def compact_database(self):
        destination, _ = QFileDialog.getSaveFileName(
            self, 'Verified pre-compaction backup', 'ppld-history-pre-compact.sqlite3',
            'SQLite database (*.sqlite3)')
        if not destination:
            return
        answer = QMessageBox.question(
            self, 'Compact Database',
            'Create the verified backup and compact the database now? The backup will be retained.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            backup, _ = self.store.compact(destination)
            self.refresh()
            QMessageBox.information(self, 'Database compacted', 'Verified backup retained at:\n' + str(backup))
        except (ContractError, sqlite3.Error) as exc:
            QMessageBox.warning(self, 'Compaction blocked', str(exc))


class MainWindow(QMainWindow):
    def __init__(self, history_path=None):
        super().__init__()
        self.setWindowTitle('Probe Plate Layout Designer')
        self.resize(1360, 920)
        self.session = Session()
        self.selected_source = None
        self.highlighted_wells = set()
        self._pinned_assignment = None
        self._rendering = False
        self.history = None
        self.history_error = ''
        self.history_path = Path(history_path or default_history_path()).expanduser().absolute()
        self._history_error_shown = False
        self.history_entry = None
        try:
            self.history = HistoryStore(self.history_path)
            self.recovery_results = self.history.recover()
        except HistorySchemaError as exc:
            self.history = None
            self.history_error = str(exc)
            self.recovery_results = []
        except ContractError as exc:
            self.history = None
            self.history_error = str(exc)
            self.recovery_results = []
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        install_theme_menu(self, QApplication.instance(), QSettings())
        working = QWidget()
        self.tabs.addTab(working, 'Working Layout')
        layout = QVBoxLayout(working)
        self.workspace_splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter = self.workspace_splitter
        layout.addWidget(splitter, 1)
        upper = QWidget()
        upper.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        top = QVBoxLayout(upper)
        buttons = QHBoxLayout()
        self.import_button = QPushButton('Import FASTA…')
        self.remove_button = QPushButton('Remove')
        self.clear_button = QPushButton('Clear')
        buttons.addWidget(self.import_button)
        buttons.addWidget(self.remove_button)
        buttons.addWidget(self.clear_button)
        buttons.addStretch()
        top.addLayout(buttons)
        self.table = SourceTable()
        self.model = SourceTableModel(self.session)
        self.table.setModel(self.model)
        self.table.horizontalHeader().setStretchLastSection(True)
        top.addWidget(self.table)
        self.input_settings_card = CollapsibleCard(
            'Input and layout settings',
            summary='Import probe FASTA files and configure deterministic plate placement.',
            settings_key='workspace/working/input_settings_expanded',
        )
        self.input_settings_card.content_layout.addWidget(upper)
        splitter.addWidget(self.input_settings_card)
        controls = QGridLayout()
        self.orientation = QComboBox()
        self.orientation.addItems(['Horizontal', 'Vertical'])
        self.allocation = QComboBox()
        self.allocation.addItems(['Target-separated', 'Continuous'])
        self.spanning = QComboBox()
        self.spanning.addItems(['Allow', 'Disallow'])
        self.source_span = QComboBox()
        self.source_span.addItems(['Global', 'Allow', 'Disallow'])
        for column, (label, widget) in enumerate((('Orientation', self.orientation), ('Allocation', self.allocation), ('Spanning', self.spanning), ('Selected FASTA spanning', self.source_span))):
            controls.addWidget(QLabel(label), 0, column)
            controls.addWidget(widget, 1, column)
        self.global_naming = QPushButton('Global naming…')
        self.source_naming = QPushButton('Selected FASTA naming…')
        controls.addWidget(self.global_naming, 2, 0, 1, 2)
        controls.addWidget(self.source_naming, 2, 2, 1, 2)
        top.addLayout(controls)
        lower = QWidget()
        lower.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        lower_layout = QVBoxLayout(lower)
        navigation = QHBoxLayout()
        self.previous_button = QPushButton('Previous')
        self.next_button = QPushButton('Next')
        self.plate_selector = QComboBox()
        navigation.addWidget(self.previous_button)
        navigation.addWidget(self.plate_selector)
        navigation.addWidget(self.next_button)
        navigation.addStretch()
        lower_layout.addLayout(navigation)
        self.plate = PlateViewer()
        lower_layout.addWidget(self.plate, 1)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setUndoRedoEnabled(False)
        self.details.setMaximumHeight(135)
        lower_layout.addWidget(self.details)
        self.plate_preview_card = CollapsibleCard(
            'Plate preview',
            summary='Review well assignment and source provenance before export.',
            settings_key='workspace/working/plate_preview_expanded',
        )
        self.plate_preview_card.content_layout.addWidget(lower)
        splitter.addWidget(self.plate_preview_card)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([480, 820])
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        bottom = QHBoxLayout()
        self.validate_button = QPushButton('Validate')
        self.save_layout_button = QPushButton('Save Layout')
        self.export_button = QPushButton('Export…')
        self.format_choice = QComboBox()
        self.format_choice.addItems(['CSV + TSV + XLSX', 'CSV', 'TSV', 'XLSX'])
        bottom.addWidget(self.validate_button)
        bottom.addWidget(self.save_layout_button)
        bottom.addWidget(self.format_choice)
        bottom.addWidget(self.export_button)
        bottom.addStretch()
        layout.addLayout(bottom)
        self._build_history_tab()
        self.import_button.clicked.connect(self.choose_files)
        self.remove_button.clicked.connect(self.remove_selected)
        self.clear_button.clicked.connect(self.clear_sources)
        self.table.filesDropped.connect(self.import_paths)
        self.model.reordered.connect(self.after_reorder)
        self.table.selectionModel().selectionChanged.connect(self.selection_changed)
        self.orientation.currentTextChanged.connect(self.placement_changed)
        self.allocation.currentTextChanged.connect(self.placement_changed)
        self.spanning.currentTextChanged.connect(self.placement_changed)
        self.source_span.currentTextChanged.connect(self.source_spanning_changed)
        self.global_naming.clicked.connect(self.edit_global_naming)
        self.source_naming.clicked.connect(self.edit_source_naming)
        self.plate_selector.currentTextChanged.connect(self.render_plate)
        self.previous_button.clicked.connect(self.previous_plate)
        self.next_button.clicked.connect(self.next_plate)
        self.plate.cellClicked.connect(self.show_details)
        self.plate.hoverChanged.connect(self.show_hover_details)
        self.validate_button.clicked.connect(self.validate)
        self.save_layout_button.clicked.connect(self.save_layout)
        self.export_button.clicked.connect(self.choose_export)
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.poll_freshness)
        self.timer.start()
        self.refresh()
        self.refresh_history()
        if self.history_error:
            QTimer.singleShot(0, self._show_history_startup_error)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        desired = Qt.Orientation.Horizontal if self.width() >= 1100 else Qt.Orientation.Vertical
        if self.workspace_splitter.orientation() != desired:
            self.workspace_splitter.setOrientation(desired)
            self.workspace_splitter.setSizes([480, 820] if desired == Qt.Orientation.Horizontal else [300, 520])

    def _build_history_tab(self):
        tab = QWidget()
        self.tabs.addTab(tab, 'History')
        outer = QVBoxLayout(tab)
        self.history_mode = QLabel('HISTORICAL READ-ONLY MODE — saved assignments are displayed without placement recomputation')
        if self.recovery_results:
            recovery = ', '.join(f'{event_id}: {state}' for event_id, state in self.recovery_results)
            self.history_mode.setText('STARTUP RECOVERY — ' + recovery + ' — historical data remains read-only')
        self.history_mode.setProperty('statusRole', 'warning')
        outer.addWidget(self.history_mode)
        filters = QGridLayout()
        self.history_date = QLineEdit()
        self.history_date.setPlaceholderText('UTC date/time')
        self.history_target = QLineEdit()
        self.history_target.setPlaceholderText('Target label')
        self.history_filename = QLineEdit()
        self.history_filename.setPlaceholderText('FASTA filename')
        self.history_search_button = QPushButton('Search')
        self.history_clear_button = QPushButton('Clear filters')
        for column, (label, widget) in enumerate((('Date', self.history_date), ('Target', self.history_target), ('FASTA', self.history_filename))):
            filters.addWidget(QLabel(label), 0, column)
            filters.addWidget(widget, 1, column)
        filters.addWidget(self.history_search_button, 0, 3)
        filters.addWidget(self.history_clear_button, 1, 3)
        outer.addLayout(filters)
        self.history_views = QTabWidget()
        self.layout_table = QTableWidget(0, 8)
        self.layout_table.setHorizontalHeaderLabels(['UTC Saved', 'Layout ID', 'Targets', 'FASTAs', 'Plates', 'Pairs', 'Exports', 'Parent Layout'])
        self.layout_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.layout_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.layout_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.layout_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.layout_table.horizontalHeader().setStretchLastSection(True)
        self.history_views.addTab(self.layout_table, 'Layouts (saved snapshots)')
        self.history_table = QTableWidget(0, 8)
        self.history_table.setHorizontalHeaderLabels(['UTC Completed', 'Export ID', 'Targets', 'FASTAs', 'Plates', 'Pairs', 'Formats', 'Verification'])
        self.history_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.history_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.history_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.history_table.horizontalHeader().setStretchLastSection(True)
        self.history_views.addTab(self.history_table, 'Exports (verified events)')
        outer.addWidget(self.history_views, 1)
        actions = QGridLayout()
        self.history_open_button = QPushButton('Open read-only')
        self.history_edit_button = QPushButton('Edit as New')
        self.history_reexport_button = QPushButton('Re-export…')
        self.history_verify_button = QPushButton('Verify export')
        self.history_delete_button = QPushButton('Delete…')
        self.history_storage_button = QPushButton('Storage Management…')
        self.history_backup_button = QPushButton('Backup history…')
        self.history_db_label = QLabel(
            'History database: ' + (str(self.history.path) if self.history else
                                    f'{self.history_path} — {self.history_error}'))
        self.history_db_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for index, button in enumerate((self.history_open_button, self.history_edit_button, self.history_reexport_button,
                                        self.history_verify_button, self.history_delete_button,
                                        self.history_storage_button, self.history_backup_button)):
            actions.addWidget(button, index // 4, index % 4)
        outer.addLayout(actions)
        outer.addWidget(self.history_db_label)
        navigation = QHBoxLayout()
        self.history_plate_selector = QComboBox()
        self.history_source_selector = QComboBox()
        navigation.addWidget(QLabel('Historical plate'))
        navigation.addWidget(self.history_plate_selector)
        navigation.addWidget(QLabel('Source highlight'))
        navigation.addWidget(self.history_source_selector)
        navigation.addStretch()
        outer.addLayout(navigation)
        self.history_plate = PlateViewer()
        outer.addWidget(self.history_plate, 2)
        self.history_details = QPlainTextEdit()
        self.history_details.setReadOnly(True)
        self.history_details.setUndoRedoEnabled(False)
        self.history_details.setMaximumHeight(135)
        outer.addWidget(self.history_details)
        self.history_search_button.clicked.connect(self.refresh_history)
        self.history_clear_button.clicked.connect(self.clear_history_filters)
        self.history_table.itemSelectionChanged.connect(self.history_selection_changed)
        self.layout_table.itemSelectionChanged.connect(self.history_selection_changed)
        self.history_views.currentChanged.connect(self.history_selection_changed)
        self.history_open_button.clicked.connect(self.open_history)
        self.history_edit_button.clicked.connect(self.edit_history_as_new)
        self.history_reexport_button.clicked.connect(self.reexport_history)
        self.history_verify_button.clicked.connect(self.verify_history_export)
        self.history_delete_button.clicked.connect(self.delete_history_item)
        self.history_storage_button.clicked.connect(self.open_storage_management)
        self.history_backup_button.clicked.connect(self.backup_history)
        self.history_plate_selector.currentTextChanged.connect(self.render_history_plate)
        self.history_source_selector.currentIndexChanged.connect(self.render_history_plate)
        self.history_plate.cellClicked.connect(self.show_history_details)
        self.history_plate.hoverChanged.connect(self.show_history_hover)

    def alert(self, title, text, warning=False):
        if warning:
            QMessageBox.warning(self, title, text)
        else:
            QMessageBox.information(self, title, text)

    def _show_history_startup_error(self):
        if self._history_error_shown or not self.history_error:
            return
        self._history_error_shown = True
        QMessageBox.critical(
            self,
            'History database unavailable',
            f'Database: {self.history_path}\n\n{self.history_error}\n\n'
            'No repair, migration, deletion, or replacement was performed. '
            'History-dependent export and history actions are disabled. '
            'Restore a verified backup or choose a valid history database before exporting.')

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, 'Import FASTA files', '', 'FASTA (*.fa *.fasta *.fna *.txt);;All files (*)')
        if paths:
            self.import_paths(paths)

    def import_paths(self, paths):
        try:
            warnings = self.session.import_paths(paths)
            if warnings:
                self.alert('Same content', '\n'.join(warnings), True)
        except DuplicateImport as exc:
            self.selected_source = exc.source_id
            self.refresh()
            self.alert('Duplicate import refused', str(exc), True)
            return
        except (ContractError, OSError) as exc:
            self.alert('Import rejected', str(exc), True)
            return
        self.refresh()

    def remove_selected(self):
        if self.selected_source:
            self.session.remove({self.selected_source})
            self.selected_source = None
            self._pinned_assignment = None
            self.refresh()

    def clear_sources(self):
        self.session.remove({s.instance_id for s in self.session.sources})
        self.selected_source = None
        self._pinned_assignment = None
        self.refresh()

    def after_reorder(self):
        self.refresh()

    def selection_changed(self, *args):
        if self._rendering:
            return
        indexes = self.table.selectionModel().selectedRows()
        self.selected_source = indexes[0].data(Qt.ItemDataRole.UserRole) if indexes else None
        self.sync_source_controls()
        self.navigate_to_selected_source()
        self.render_plate()

    def navigate_to_selected_source(self):
        if not self.selected_source or not self.session.plan:
            return
        plates = [a.plate for a in self.session.plan.assignments if a.source_id == self.selected_source]
        if plates and self.plate_selector.currentText() not in plates:
            self.plate_selector.setCurrentText(plates[0])

    def sync_source_controls(self):
        option = self.session.overrides.get(self.selected_source)
        self.source_span.blockSignals(True)
        self.source_span.setCurrentText(option.spanning if option and option.spanning else 'Global')
        self.source_span.blockSignals(False)
        self.source_span.setEnabled(self.selected_source is not None)
        self.source_naming.setEnabled(self.selected_source is not None)

    def placement_changed(self, *args):
        self.session.policy = replace(self.session.policy, orientation=self.orientation.currentText(), allocation=self.allocation.currentText(), spanning=self.spanning.currentText())
        self.session.recompute()
        self.refresh()

    def source_spanning_changed(self, value):
        if self.selected_source:
            option = self.session.overrides.get(self.selected_source)
            self.session.set_source_options(self.selected_source, spanning=None if value == 'Global' else value, naming=option.naming if option else None)
            self.refresh()

    def apply_naming(self, policy, source_id=None):
        if source_id:
            option = self.session.overrides.get(source_id)
            self.session.set_source_options(source_id, spanning=option.spanning if option else None, naming=policy)
        else:
            self.session.naming = policy
            self.session.recompute()
        self.refresh()

    def _naming_dialog(self, source=None):
        option = self.session.overrides.get(source.instance_id) if source else None
        policy = option.naming if option and option.naming else self.session.naming
        sample = source or (self.session.sources[0] if self.session.sources else None)
        return NamingDialog(policy, sample.records[0] if sample else None, sample.header_contract if sample else None, override=source is not None, parent=self)

    def edit_global_naming(self):
        dialog = self._naming_dialog()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.apply_naming(dialog.policy())

    def edit_source_naming(self):
        source = next((s for s in self.session.sources if s.instance_id == self.selected_source), None)
        if source:
            dialog = self._naming_dialog(source)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.apply_naming(dialog.policy() if dialog.enabled_override.isChecked() else None, source.instance_id)

    def refresh(self):
        self._rendering = True
        previous_plate = self.plate_selector.currentText()
        self.model.refresh()
        for row, source in enumerate(self.session.sources):
            if source.instance_id == self.selected_source:
                self.table.selectRow(row)
        self.plate_selector.blockSignals(True)
        self.plate_selector.clear()
        plates = list(dict.fromkeys(a.plate for a in self.session.plan.assignments)) if self.session.plan else []
        self.plate_selector.addItems(plates)
        if previous_plate in plates:
            self.plate_selector.setCurrentText(previous_plate)
        self.plate_selector.blockSignals(False)
        self._rendering = False
        self.sync_source_controls()
        self.navigate_to_selected_source()
        total_pairs = sum(len(s.pairs) for s in self.session.sources)
        used = len(self.session.plan.assignments) if self.session.plan else 0
        unassigned = total_pairs * 2 - used
        self.summary.setText(f'{len(plates)} plates • {used} used wells • {len(plates) * 96 - used} empty wells • {total_pairs} pairs • {unassigned} unassigned/error records' + ('\n' + self.session.error if self.session.error else ''))
        self.input_settings_card.set_summary(
            f'{len(self.session.sources)} FASTA file(s) • {self.orientation.currentText()} • '
            f'{self.allocation.currentText()} • spanning {self.spanning.currentText().lower()}'
        )
        self.plate_preview_card.set_summary(
            f'{len(plates)} plate(s) • {used} assigned wells • '
            + (self.plate_selector.currentText() or 'No plate selected')
        )
        self.save_layout_button.setEnabled(bool(self.history and self.session.plan and self.session.plan.assignments))
        self.export_button.setEnabled(bool(self.history and self.session.plan and self.session.plan.assignments))
        self.remove_button.setEnabled(self.selected_source is not None)
        self.clear_button.setEnabled(bool(self.session.sources))
        self.render_plate()

    def render_plate(self, *args):
        assignments = self.session.plan.assignments if self.session.plan else ()
        if self._pinned_assignment:
            self._pinned_assignment = next((a for a in assignments
                if (a.source_id, a.record_ordinal) == (self._pinned_assignment.source_id, self._pinned_assignment.record_ordinal)), None)
        self.highlighted_wells = {(a.plate, a.well) for a in assignments if a.source_id == self.selected_source}
        current = self.plate_selector.currentText()
        try:
            self.plate.set_layout(self.session.plan, current, self.selected_source)
        except ContractError as exc:
            self.details.setPlainText('Viewer blocked: ' + str(exc))
        self.previous_button.setEnabled(self.plate_selector.currentIndex() > 0)
        self.next_button.setEnabled(0 <= self.plate_selector.currentIndex() < self.plate_selector.count() - 1)

    def previous_plate(self):
        self.plate_selector.setCurrentIndex(max(0, self.plate_selector.currentIndex() - 1))

    def next_plate(self):
        self.plate_selector.setCurrentIndex(min(self.plate_selector.count() - 1, self.plate_selector.currentIndex() + 1))

    def show_details(self, row, col):
        self._pinned_assignment = self.plate.assignment_at(row, col)
        self._show_assignment_summary(self._pinned_assignment, row=row, col=col)

    def show_hover_details(self, value):
        if value is None:
            if self._pinned_assignment:
                self._show_assignment_summary(self._pinned_assignment)
            else:
                self.details.clear()
        elif isinstance(value, tuple):
            plate, well = value
            self.details.setPlainText(f'Plate: {plate or "Unavailable"}\nWell: {well or "Unavailable"}\nStatus: Empty')
        else:
            self._show_assignment_summary(value)

    def _show_assignment_summary(self, assignment, *, row=None, col=None):
        if assignment is None:
            well = f'{"ABCDEFGH"[row]}{col + 1}' if row is not None and col is not None else 'Unavailable'
            self.details.setPlainText(f'Plate: {self.plate_selector.currentText() or "Unavailable"}\nWell: {well}\nStatus: Empty')
            return
        source = next((s for s in self.session.sources if s.instance_id == assignment.source_id), None)
        filename = Path(source.path).name if source else 'Unavailable'
        self.details.setPlainText(
            f'Plate: {assignment.plate}\nWell: {assignment.well}\nSource FASTA: {filename}\n'
            f'Target: {assignment.target}\nPair ID: {assignment.candidate}\nArm: {assignment.side}\n'
            f'Original Name: {assignment.original_name}\nOutput Name: {assignment.output_name}\n'
            f'Complete synthesized sequence: {assignment.sequence}\nSequence length: {len(assignment.sequence)}'
        )

    def validate(self):
        self.session.recompute()
        self.refresh()
        self.alert('Validation', self.session.error or 'All source snapshots, complete pairs, names and placements are valid.', bool(self.session.error))

    def save_layout(self):
        self.session.recompute()
        self.refresh()
        if not self.history or not self.session.plan or not self.session.plan.assignments:
            self.alert('Save Layout blocked', self.history_error or self.session.error or 'Import a valid source first.', True)
            return
        try:
            layout_id, created = self.history.save_layout(
                self.session.plan, parent_layout_id=self.session.parent_layout_id)
            self.session.parent_layout_id = layout_id
            self.refresh_history()
            if created:
                self.alert('Layout saved', f'Layout ID: {layout_id}\nNo export files or Export Event were created.')
            else:
                self.alert('Layout already saved', f'Layout ID: {layout_id}\nThe identical active snapshot was reused.')
        except (ContractError, sqlite3.Error) as exc:
            self.alert('Save Layout blocked', str(exc), True)

    def poll_freshness(self):
        previous = self.session.error
        self.session.recompute()
        if self.session.error != previous:
            self.refresh()

    def choose_export(self):
        self.session.recompute()
        self.refresh()
        if not self.session.plan or not self.session.plan.assignments:
            self.alert('Export blocked', self.session.error or 'Import a valid source first.', True)
            return
        parent = QFileDialog.getExistingDirectory(self, 'Choose export parent directory')
        if not parent:
            return
        name, ok = QInputDialog.getText(self, 'New export directory', 'Directory name (must not already exist)', text='probe_plate_export')
        if not ok:
            return
        if not name or name in {'.', '..'} or Path(name).name != name:
            self.alert('Export blocked', 'Choose a single new directory name.', True)
            return
        formats = {'CSV + TSV + XLSX': ('csv', 'tsv', 'xlsx'), 'CSV': ('csv',), 'TSV': ('tsv',), 'XLSX': ('xlsx',)}[self.format_choice.currentText()]
        try:
            if not self.history:
                raise ContractError(self.history_error or 'History database is unavailable')
            saved_layout_id = self.history.find_saved_layout(self.session.plan)
            if saved_layout_id:
                export_id, destination = self.history.export_saved_layout(
                    saved_layout_id, Path(parent) / name, formats)
            else:
                export_id, destination = self.history.export_current(
                    Path(parent) / name, ExportPlan(self.session.plan, formats),
                    parent_layout_id=self.session.parent_layout_id,
                    stored_working_copy=bool(self.session._stored_source_ids))
            self.refresh_history()
            self.alert('Export verified and saved to history', f'{destination}\nExport ID: {export_id}')
        except (ContractError, OSError, ImportError, sqlite3.Error) as exc:
            self.session.recompute()
            self.refresh()
            self.alert('Export blocked', str(exc), True)

    def selected_history_id(self):
        rows = self.history_table.selectionModel().selectedRows() if self.history_table.selectionModel() else []
        return rows[0].data(Qt.ItemDataRole.UserRole) if rows else None

    def selected_layout_id(self):
        rows = self.layout_table.selectionModel().selectedRows() if self.layout_table.selectionModel() else []
        return rows[0].data(Qt.ItemDataRole.UserRole) if rows else None

    def selected_history_item(self):
        if self.history_views.currentIndex() == 0:
            return ('LAYOUT', self.selected_layout_id())
        return ('EXPORT', self.selected_history_id())

    def refresh_history(self, *args):
        self.layout_table.setRowCount(0)
        self.history_table.setRowCount(0)
        if not self.history:
            self.history_mode.setText('HISTORY UNAVAILABLE — ' + self.history_error)
            for widget in (self.history_date, self.history_target, self.history_filename,
                           self.history_search_button, self.history_clear_button,
                           self.history_open_button, self.history_edit_button,
                           self.history_reexport_button, self.history_verify_button,
                           self.history_delete_button, self.history_storage_button,
                           self.history_backup_button):
                widget.setEnabled(False)
            return
        try:
            layouts = self.history.search_layouts(
                date_text=self.history_date.text().strip(), target=self.history_target.text(),
                filename=self.history_filename.text())
            for index, row in enumerate(layouts):
                self.layout_table.insertRow(index)
                values = [row['saved_at'], row['layout_id'], row['targets'] or '', row['filenames'] or '',
                          row['plate_count'], row['pair_count'], row['export_count'], row['parent_layout_id'] or '']
                for column, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    item.setData(Qt.ItemDataRole.UserRole, row['layout_id'])
                    self.layout_table.setItem(index, column, item)
            rows = self.history.search(date_text=self.history_date.text().strip(), target=self.history_target.text(), filename=self.history_filename.text())
            for index, row in enumerate(rows):
                self.history_table.insertRow(index)
                values = [row['completed_at'], row['export_id'], row['targets'] or '', row['filenames'] or '',
                          row['plate_count'], row['pair_count'], ', '.join(json.loads(row['formats_json'])), row['verification_status']]
                for column, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    item.setData(Qt.ItemDataRole.UserRole, row['export_id'])
                    self.history_table.setItem(index, column, item)
            self.history_backup_button.setEnabled(True)
            self.history_storage_button.setEnabled(True)
            self.history_selection_changed()
        except (ContractError, sqlite3.Error) as exc:
            self.history_mode.setText('HISTORY INTEGRITY ERROR — ' + str(exc))
            self.history_open_button.setEnabled(False)
            self.history_edit_button.setEnabled(False)
            self.history_reexport_button.setEnabled(False)
            self.history_verify_button.setEnabled(False)
            self.history_delete_button.setEnabled(False)

    def clear_history_filters(self):
        self.history_date.clear()
        self.history_target.clear()
        self.history_filename.clear()
        self.refresh_history()

    def history_selection_changed(self):
        kind, item_id = self.selected_history_item()
        enabled = item_id is not None
        self.history_open_button.setEnabled(enabled)
        self.history_edit_button.setEnabled(enabled and kind == 'LAYOUT')
        self.history_reexport_button.setEnabled(enabled)
        self.history_verify_button.setEnabled(enabled and kind == 'EXPORT')
        self.history_delete_button.setEnabled(enabled)

    def open_history(self):
        kind, item_id = self.selected_history_item()
        if not item_id or not self.history:
            return
        try:
            self.history_entry = (self.history.get_layout(item_id) if kind == 'LAYOUT'
                                  else self.history.get(item_id))
            self.history_entry['history_kind'] = kind
            layout = self.history_entry['layout']
            plates = list(dict.fromkeys(a.plate for a in layout.assignments))
            self.history_plate_selector.blockSignals(True)
            self.history_plate_selector.clear()
            self.history_plate_selector.addItems(plates)
            self.history_plate_selector.blockSignals(False)
            self.history_source_selector.blockSignals(True)
            self.history_source_selector.clear()
            self.history_source_selector.addItem('All sources', None)
            for source in layout.sources:
                self.history_source_selector.addItem(Path(source.path).name, source.instance_id)
            self.history_source_selector.blockSignals(False)
            self.history_mode.setText(
                f'HISTORICAL READ-ONLY MODE — {kind.title()} {item_id} — saved assignments; no placement recomputation')
            self.render_history_plate()
        except (ContractError, sqlite3.Error) as exc:
            self.alert('History open blocked', str(exc), True)

    def render_history_plate(self, *args):
        if not self.history_entry:
            self.history_plate.set_layout(None, '')
            return
        layout = self.history_entry['layout']
        self.history_plate.set_layout(layout, self.history_plate_selector.currentText(), self.history_source_selector.currentData())

    def _history_assignment_summary(self, assignment):
        if assignment is None:
            self.history_details.clear()
            return
        source = next((s for s in self.history_entry['layout'].sources if s.instance_id == assignment.source_id), None)
        label = self.history_entry.get('export_id') or self.history_entry.get('layout_id')
        self.history_details.setPlainText(
            f'Historical {self.history_entry.get("history_kind", "EXPORT").lower()}: {label}\nPlate: {assignment.plate}\nWell: {assignment.well}\n'
            f'Source FASTA: {Path(source.path).name if source else "Unavailable"}\nTarget: {assignment.target}\n'
            f'Pair ID: {assignment.candidate}\nArm: {assignment.side}\nOriginal Name: {assignment.original_name}\n'
            f'Output Name: {assignment.output_name}\nComplete synthesized sequence: {assignment.sequence}\nSequence length: {len(assignment.sequence)}')

    def show_history_details(self, row, col):
        assignment = self.history_plate.assignment_at(row, col)
        if assignment:
            self._history_assignment_summary(assignment)
        else:
            label = self.history_entry.get('export_id') or self.history_entry.get('layout_id')
            self.history_details.setPlainText(f'Historical item: {label}\nPlate: {self.history_plate_selector.currentText()}\nWell: {"ABCDEFGH"[row]}{col + 1}\nStatus: Empty')

    def show_history_hover(self, value):
        if value is None:
            self.history_details.clear()
        elif isinstance(value, tuple):
            plate, well = value
            label = self.history_entry.get('export_id') or self.history_entry.get('layout_id')
            self.history_details.setPlainText(f'Historical item: {label}\nPlate: {plate}\nWell: {well}\nStatus: Empty')
        else:
            self._history_assignment_summary(value)

    def reexport_history(self):
        kind, item_id = self.selected_history_item()
        if not item_id or not self.history:
            return
        parent = QFileDialog.getExistingDirectory(self, 'Choose re-export parent directory')
        if not parent:
            return
        name, ok = QInputDialog.getText(self, 'New re-export directory', 'Directory name (must not already exist)', text='probe_plate_reexport')
        if not ok:
            return
        if not name or name in {'.', '..'} or Path(name).name != name:
            self.alert('Re-export blocked', 'Choose a single new directory name.', True)
            return
        try:
            if kind == 'LAYOUT':
                new_id, destination = self.history.export_saved_layout(item_id, Path(parent) / name)
            else:
                new_id, destination = self.history.reexport(item_id, Path(parent) / name)
            self.refresh_history()
            self.alert('Re-export verified and saved to history',
                       f'{destination}\nExport ID: {new_id}\nSource {kind.title()}: {item_id}')
        except (ContractError, OSError, ImportError, sqlite3.Error) as exc:
            self.alert('Re-export blocked', str(exc), True)

    def verify_history_export(self):
        export_id = self.selected_history_id()
        if not export_id or not self.history:
            return
        try:
            self.history.verify_export(export_id)
            self.alert('History export verified', export_id)
        except (ContractError, sqlite3.Error) as exc:
            self.alert('History verification failed', str(exc), True)

    def edit_history_as_new(self):
        layout_id = self.selected_layout_id()
        if not layout_id or not self.history:
            return
        try:
            entry = self.history.get_layout(layout_id)
            self.session.load_layout(entry['layout'], layout_id)
            for control, value in ((self.orientation, self.session.policy.orientation),
                                   (self.allocation, self.session.policy.allocation),
                                   (self.spanning, self.session.policy.spanning)):
                control.blockSignals(True)
                control.setCurrentText(value)
                control.blockSignals(False)
            self.selected_source = None
            self._pinned_assignment = None
            self.tabs.setCurrentIndex(0)
            self.refresh()
            self.alert('Edit as New',
                       f'Unsaved working copy created from Layout {layout_id}.\nNo database record was created.')
        except (ContractError, sqlite3.Error) as exc:
            self.alert('Edit as New blocked', str(exc), True)

    def delete_history_item(self):
        kind, item_id = self.selected_history_item()
        if not item_id or not self.history:
            return
        answer = QMessageBox.question(
            self, 'Delete history item',
            f'Soft-delete selected {kind.lower()} {item_id}? It can be restored in Storage Management.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.history.soft_delete(kind, item_id, reason='GUI history delete')
            self.history_entry = None
            self.refresh_history()
            self.history_plate.set_layout(None, '')
            self.history_details.clear()
        except (ContractError, sqlite3.Error) as exc:
            self.alert('Delete blocked', str(exc), True)

    def open_storage_management(self):
        if not self.history:
            return
        dialog = StorageManagementDialog(self.history, self)
        dialog.exec()
        self.refresh_history()

    def backup_history(self):
        if not self.history:
            return
        destination, _ = QFileDialog.getSaveFileName(self, 'Create verified history backup', 'ppld-history-backup.sqlite3', 'SQLite database (*.sqlite3)')
        if not destination:
            return
        try:
            path = self.history.backup(destination)
            self.alert('History backup verified', str(path))
        except (ContractError, sqlite3.Error) as exc:
            self.alert('History backup failed', str(exc), True)


def main(argv=None):
    paths = sys.argv[1:] if argv is None else argv
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName('Probe Plate Layout Designer')
    app.setOrganizationName('Split Probe Designer')
    apply_design_system(app, QSettings())
    window = MainWindow()
    window.show()
    if paths:
        window.import_paths(paths)
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
