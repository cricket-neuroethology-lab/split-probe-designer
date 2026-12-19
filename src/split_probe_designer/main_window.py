from __future__ import annotations

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtWidgets import (
    QApplication,
    QLabel,
    QMainWindow,
    QMessageBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from split_probe_designer.ui.tabs.assets_tab import AssetsTab
from split_probe_designer.ui.tabs.results_tab import ResultsTab
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab
from split_probe_designer.ui.design_system import install_theme_menu


class MainWindow(QMainWindow):
    """Main application window with startup rehydration after runtime_context injection."""

    def __init__(self) -> None:
        super().__init__()
        self.runtime_context = None

        self.setWindowTitle("split-probe-designer")
        self.resize(1280, 900)
        self.setMinimumSize(960, 640)

        self._tab_widget = QTabWidget(self)
        self._tab_widget.setDocumentMode(True)
        self._tab_widget.setTabPosition(QTabWidget.TabPosition.North)
        self._tab_widget.setMovable(False)
        self._tab_widget.setUsesScrollButtons(False)
        self._tab_widget.setElideMode(Qt.TextElideMode.ElideRight)

        self._run_setup_tab = RunSetupTab(self)
        self._results_tab = ResultsTab(self)
        self._assets_tab = AssetsTab(self)

        self._tab_widget.addTab(self._assets_tab, "1  Inputs & References")
        self._tab_widget.addTab(self._run_setup_tab, "2  Design & Run")
        self._tab_widget.addTab(self._results_tab, "3  Results, Export & History")
        self._tab_widget.setCurrentWidget(self._run_setup_tab)

        workspace = QWidget(self)
        workspace_layout = QVBoxLayout(workspace)
        workspace_layout.setContentsMargins(16, 12, 16, 16)
        workspace_layout.setSpacing(8)
        heading = QLabel("Split Probe Designer", workspace)
        heading.setProperty("d1Heading", True)
        subtitle = QLabel(
            "Prepare references, configure a design run, then inspect and export verified results.",
            workspace,
        )
        subtitle.setProperty("d1Secondary", True)
        workspace_layout.addWidget(heading)
        workspace_layout.addWidget(subtitle)
        workspace_layout.addWidget(self._tab_widget, 1)
        self.setCentralWidget(workspace)
        self._tab_widget.currentChanged.connect(self._on_tab_changed)
        app = QApplication.instance()
        if app is not None:
            install_theme_menu(self, app, QSettings())


    def _on_tab_changed(self, index: int) -> None:
        widget = self._tab_widget.widget(index)
        callback = getattr(widget, "on_tab_activated", None)
        if callable(callback):
            callback()

    def show_results_tab_for_run(self, run_id: str, *, refresh_now: bool = True) -> None:
        run_id = str(run_id or "").strip()
        load_method = getattr(self._results_tab, "load_run_id_for_display", None)
        if callable(load_method):
            load_method(run_id, refresh_now=refresh_now)
        self._tab_widget.setCurrentWidget(self._results_tab)

    # [P0046] begin

    def restore_targets_from_run(self, records: list[dict], *, mode: str = "replace") -> None:
        restore_method = getattr(self._run_setup_tab, "restore_targets", None)
        if callable(restore_method):
            restore_method(records, mode=mode)
        self._tab_widget.setCurrentWidget(self._run_setup_tab)

    def closeEvent(self, event) -> None:  # noqa: N802
        tab = self._run_setup_tab
        has_active_worker = getattr(tab, "has_active_design_worker", None)
        if not callable(has_active_worker) or not has_active_worker():
            tab.stop_status_polling()
            event.accept()
            return

        message_builder = getattr(tab, "active_design_worker_close_message", None)
        body = message_builder() if callable(message_builder) else (
            "Design Run is still running.\n\n"
            "Closing now may interrupt the run and leave partial outputs.\n\n"
            "Do you want to stop the run and close the app?"
        )

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Active Design Run")
        box.setText(body)

        cancel_button = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        close_button = box.addButton("Stop Run and Close", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(cancel_button)
        box.exec()

        if box.clickedButton() is cancel_button:
            event.ignore()
            return

        abort_method = getattr(tab, "request_abort_active_design_worker", None)
        if callable(abort_method):
            abort_method()

        tab.stop_status_polling()
        event.accept()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._run_setup_tab.resume_status_polling()
    # [P0046] end

    # [P0027c] begin
    def set_runtime_context(self, runtime_context) -> None:
        self.runtime_context = runtime_context
        self._notify_runtime_context_ready()

    def _notify_runtime_context_ready(self) -> None:
        for tab in (
            self._run_setup_tab,
            self._results_tab,
            self._assets_tab,
        ):
            callback = getattr(tab, "on_runtime_context_ready", None)
            if callable(callback):
                callback()
    # [P0027c] end
