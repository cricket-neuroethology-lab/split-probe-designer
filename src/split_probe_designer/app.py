from __future__ import annotations

import sys
import traceback

from PyQt5.QtWidgets import QApplication, QMessageBox

from split_probe_designer.bootstrap import initialize_runtime_context
from split_probe_designer.main_window import MainWindow


# [P0007] begin
# [P0027c] begin
def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("split-probe-designer")
    app.setOrganizationName("split-probe-designer")

    try:
        runtime_context = initialize_runtime_context()
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        QMessageBox.critical(
            None,
            "Startup Error",
            (
                "Failed to initialize application paths and databases.\n\n"
                f"{type(exc).__name__}: {exc}"
            ),
        )
        return 1

    window = MainWindow()
    window.set_runtime_context(runtime_context)
    window.show()

    return app.exec_()
# [P0027c] end
# [P0007] end
