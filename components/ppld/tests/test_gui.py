from pathlib import Path
from dataclasses import replace
import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from PyQt6.QtCore import Qt, QMimeData, QPointF, QUrl, QModelIndex
from PyQt6.QtGui import QDropEvent, QDragEnterEvent, QDragMoveEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QFileDialog, QAbstractItemView, QInputDialog
from probe_plate_layout.gui import MainWindow, MIME, NamingDialog
from probe_plate_layout.models import NamingPolicy
from probe_plate_layout.exporting import ExportPlan, canonical_json, verify_bundle
from probe_plate_layout.history import PREPARATION_SCHEMA
from .helpers import source, fasta

APP = QApplication.instance() or QApplication([])


class GuiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ppld-gui-')
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.a = source(self.root, ['A'] * 49, 'a.fa')
        self.b = source(self.root, ['B'], 'b.fa')
        self.window = MainWindow(history_path=self.root / 'history.sqlite3')
        self.window.show()
        self.window.timer.stop()
        APP.processEvents()
        self.alerts = []
        self.window.alert = lambda *args: self.alerts.append(args)
        self.addCleanup(self.window.close)

    def test_multiselect_import_duplicate_highlight_navigation_remove_clear(self):
        with patch.object(QFileDialog, 'getOpenFileNames', return_value=([self.a.path, self.b.path], 'FASTA')):
            QTest.mouseClick(self.window.import_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.window.model.rowCount(), 2)
        self.assertTrue(self.window.export_button.isEnabled())
        self.window.import_paths([self.a.path])
        self.assertEqual(self.window.model.rowCount(), 2)
        self.assertEqual(self.window.selected_source, self.window.session.sources[0].instance_id)
        self.assertEqual(len(self.window.highlighted_wells), 98)
        self.assertEqual({p for p, w in self.window.highlighted_wells}, {'Plate_01', 'Plate_02'})
        QTest.mouseClick(self.window.next_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.window.plate_selector.currentText(), 'Plate_02')
        QTest.mouseClick(self.window.previous_button, Qt.MouseButton.LeftButton)
        self.window.show_details(0, 0)
        self.assertIn('aaCG', self.window.details.toPlainText())
        QTest.mouseClick(self.window.remove_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.window.model.rowCount(), 1)
        QTest.mouseClick(self.window.clear_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.window.model.rowCount(), 0)
        self.assertFalse(self.window.export_button.isEnabled())

    def test_startup_recovery_does_not_adopt_prior_completed_export(self):
        self.window.import_paths([self.b.path])
        plan = ExportPlan(self.window.session.plan, ('csv',))
        first_id, destination = self.window.history.export_current(self.root / 'published', plan)
        event_id = 'd' * 32
        with sqlite3.connect(self.window.history.path) as con:
            first = con.execute('SELECT layout_id,created_at,formats_json FROM exports WHERE export_id=?', (first_id,)).fetchone()
            layout_hash = con.execute('SELECT snapshot_sha256 FROM layouts WHERE layout_id=?', (first[0],)).fetchone()[0]
            preparation = {'schema': PREPARATION_SCHEMA, 'event_id': event_id,
                           'layout_sha256': layout_hash, 'destination': str(destination),
                           'reservation_nonce': 'e' * 32}
            con.execute('INSERT INTO exports(export_id,layout_id,created_at,state,destination,formats_json,artifacts_json) VALUES (?,?,?,?,?,?,?)',
                        (event_id, first[0], first[1], 'PREPARING', str(destination),
                         first[2], canonical_json(preparation)))
        restarted = MainWindow(history_path=self.window.history.path)
        self.addCleanup(restarted.close)
        restarted.timer.stop()
        self.assertEqual(restarted.recovery_results, [(event_id, 'RECOVERY_REQUIRED')])
        self.assertEqual([row['export_id'] for row in restarted.history.search()], [first_id])

    def test_external_drop_internal_move_and_mime_collision(self):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(self.a.path), QUrl.fromLocalFile(self.b.path)])
        enter = QDragEnterEvent(self.window.table.viewport().rect().center(), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.window.table.viewport(), enter)
        move = QDragMoveEvent(self.window.table.viewport().rect().center(), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.window.table.viewport(), move)
        drop = QDropEvent(QPointF(self.window.table.viewport().rect().center()), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.window.table.viewport(), drop)
        self.assertEqual(self.window.model.rowCount(), 2)
        ids = [s.instance_id for s in self.window.session.sources]
        self.window.table.selectRow(0)
        APP.processEvents()
        internal = self.window.model.mimeData([self.window.model.index(0, 0)])
        self.assertTrue(self.window.model.dropMimeData(internal, Qt.DropAction.MoveAction, 2, 0, QModelIndex()))
        self.assertEqual([s.instance_id for s in self.window.session.sources], ids[::-1])
        self.assertEqual(self.window.selected_source, ids[0])
        self.assertEqual(self.window.session.plan.assignments[0].source_id, ids[1])
        self.assertIn('Plate_01', self.window.model.data(self.window.model.index(0, 5)))
        mixed = QMimeData()
        mixed.setUrls([QUrl.fromLocalFile(self.a.path)])
        mixed.setData(MIME, json.dumps([ids[0]]).encode())
        self.assertFalse(self.window.model.dropMimeData(mixed, Qt.DropAction.MoveAction, 0, 0, QModelIndex()))
        self.window.table.dropEvent(QDropEvent(QPointF(1, 1), Qt.DropAction.CopyAction, mixed, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(self.window.model.rowCount(), 2)

    def test_global_and_source_naming_dialogs_and_spanning_controls(self):
        self.window.import_paths([self.a.path, self.b.path])
        before = [(a.source_id, a.record_ordinal, a.plate, a.well) for a in self.window.session.plan.assignments]
        dialog = self.window._naming_dialog()
        self.addCleanup(dialog.close)
        dialog.original.setChecked(False)
        dialog.prefix.setText('Global_')
        self.assertIn('Global_', dialog.preview.toPlainText())
        with patch.object(self.window, '_naming_dialog', return_value=dialog), patch.object(dialog, 'exec', return_value=QDialog.DialogCode.Accepted):
            QTest.mouseClick(self.window.global_naming, Qt.MouseButton.LeftButton)
        self.window.table.selectRow(0)
        APP.processEvents()
        source_dialog = self.window._naming_dialog(self.window.session.sources[0])
        self.addCleanup(source_dialog.close)
        source_dialog.original.setChecked(False)
        source_dialog.prefix.setText('Local_')
        with patch.object(self.window, '_naming_dialog', return_value=source_dialog), patch.object(source_dialog, 'exec', return_value=QDialog.DialogCode.Accepted):
            QTest.mouseClick(self.window.source_naming, Qt.MouseButton.LeftButton)
        after = [(a.source_id, a.record_ordinal, a.plate, a.well) for a in self.window.session.plan.assignments]
        self.assertEqual(before, after)
        self.assertTrue(self.window.session.plan.assignments[0].output_name.startswith('Local_'))
        self.window.source_span.setCurrentText('Disallow')
        self.assertIsNone(self.window.session.plan)
        self.assertFalse(self.window.export_button.isEnabled())
        self.window.source_span.setCurrentText('Allow')
        self.assertIsNotNone(self.window.session.plan)
        self.window.orientation.setCurrentText('Vertical')
        self.assertEqual([a.well for a in self.window.session.plan.assignments[:2]], ['A1', 'A2'])
        self.window.allocation.setCurrentText('Continuous')
        self.window.spanning.setCurrentText('Disallow')
        self.assertIsNotNone(self.window.session.plan)  # first source has explicit Allow
        QTest.mouseClick(self.window.validate_button, Qt.MouseButton.LeftButton)
        self.assertIn('Validation', self.alerts[-1])

    def test_invalid_import_stale_and_readonly_view(self):
        self.window.import_paths([self.b.path])
        valid = self.window.session.plan
        bad = self.root / 'bad.fa'
        bad.write_text('bad')
        self.window.import_paths([str(bad)])
        self.assertEqual(self.window.session.plan, valid)
        self.assertTrue(self.window.export_button.isEnabled())
        Path(self.b.path).write_text(fasta(['CHANGED']))
        self.window.poll_freshness()
        self.assertFalse(self.window.export_button.isEnabled())
        self.assertIn('Stale', self.window.summary.text())
        self.assertEqual(self.window.plate.editTriggers(), QAbstractItemView.EditTrigger.NoEditTriggers)
        self.assertEqual(self.window.plate.dragDropMode(), QAbstractItemView.DragDropMode.NoDragDrop)
        self.assertFalse(self.window.details.isUndoRedoEnabled())
        self.assertTrue(self.window.details.isReadOnly())

    def test_gui_export_connection_semantic_readback(self):
        self.window.import_paths([self.b.path])
        from PyQt6.QtWidgets import QInputDialog
        with patch.object(QFileDialog, 'getExistingDirectory', return_value=str(self.root)), patch.object(QInputDialog, 'getText', return_value=('gui_export', True)):
            QTest.mouseClick(self.window.export_button, Qt.MouseButton.LeftButton)
        self.assertTrue(verify_bundle(self.root / 'gui_export', ExportPlan(self.window.session.plan)))
        self.assertEqual(self.alerts[-1][0], 'Export verified and saved to history')
        self.assertEqual(len(self.window.history.search()), 1)

    def test_history_gui_search_open_highlight_hover_and_reexport(self):
        self.window.import_paths([self.a.path, self.b.path])
        export_id, _ = self.window.history.export_current(self.root / 'historical', ExportPlan(self.window.session.plan, ('csv',)))
        self.window.history_target.setText('A')
        self.window.refresh_history()
        self.assertGreaterEqual(self.window.history_table.rowCount(), 1)
        self.window.history_views.setCurrentIndex(1)
        self.window.history_table.selectRow(0)
        self.window.open_history()
        self.assertEqual(self.window.history_entry['export_id'], export_id)
        self.assertIn('no placement recomputation', self.window.history_mode.text())
        self.assertEqual(self.window.history_plate.assignment_at(0, 0).sequence, 'aaCG')
        self.window.history_source_selector.setCurrentIndex(1)
        self.assertIsNotNone(self.window.history_plate._selected_source)
        self.window.history_plate._set_hover('A1')
        self.assertIn('Historical export:', self.window.history_details.toPlainText())
        Path(self.a.path).unlink()
        Path(self.b.path).unlink()
        with patch.object(QFileDialog, 'getExistingDirectory', return_value=str(self.root)), patch.object(QInputDialog, 'getText', return_value=('historical_reexport', True)):
            self.window.reexport_history()
        self.assertEqual(len(self.window.history.search()), 2)
        self.assertTrue((self.root / 'historical_reexport' / 'Plate_01.csv').is_file())
