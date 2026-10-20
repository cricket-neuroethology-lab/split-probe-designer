from __future__ import annotations

import inspect
import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication

from split_probe_designer import app as application_module
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab
from split_probe_designer.ui.widgets.run_config_selector_panel import RunConfigSelectorPanel


class OwnerGuiRestorationIconContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_tab1_matches_historical_panel_and_height_contract(self) -> None:
        with (
            patch.object(RunConfigSelectorPanel, "refresh_from_asset_db", return_value=None),
            patch.object(RunSetupTab, "_reload_adaptor_pair_selector", return_value=None),
            patch.object(RunSetupTab, "refresh_validation_summary", return_value=None),
            patch.object(RunSetupTab, "_poll_run_status", return_value=None),
        ):
            tab = RunSetupTab()
        self.addCleanup(tab.close)

        lower_layout = tab.main_splitter.widget(1).layout()
        self.assertEqual((lower_layout.stretch(0), lower_layout.stretch(1)), (1, 2))
        self.assertEqual(tab.summary_label.maximumHeight(), 120)
        self.assertEqual(tab.validation_log.maximumHeight(), 160)

        tab.resize(1280, 900)
        tab.show()
        self.app.processEvents()
        self.assertGreater(tab.validation_group.width(), tab.run_config_panel.width())
        self.assertEqual(tab.run_config_panel.annotation_button.maximumWidth(), 16777215)
        self.assertEqual(tab.run_config_panel.settings_button.maximumWidth(), 16777215)

    def test_macos_runtime_does_not_replace_bundle_icon_with_raw_png(self) -> None:
        source = Path(inspect.getsourcefile(application_module) or "").read_text()
        self.assertNotIn("setWindowIcon(", source)
        self.assertNotIn("setApplicationIcon(", source)

    def test_launcher_uses_canonical_bundle_icon_contract(self) -> None:
        repository_root = Path(__file__).resolve().parents[1]
        installer = (repository_root / "scripts" / "install_macos_launcher.sh").read_text()
        self.assertIn(
            'ICON_SOURCE_PNG="${REPO_ROOT}/assets/app_icon/split_probe_designer_icon.png"',
            installer,
        )
        self.assertIn("<key>CFBundleIconFile</key>", installer)
        self.assertIn("<string>SplitProbeDesigner</string>", installer)
        self.assertNotIn("setWindowIcon", installer)
        self.assertTrue(
            (repository_root / "assets" / "app_icon" / "split_probe_designer_icon.png").is_file()
        )


if __name__ == "__main__":
    unittest.main()
