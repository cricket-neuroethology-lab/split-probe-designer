from __future__ import annotations

import tomllib
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]


class PackageDataContractTests(unittest.TestCase):
    def test_required_runtime_resources_are_declared_as_package_data(self) -> None:
        config = tomllib.loads(
            (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        )
        package_data = config["tool"]["setuptools"]["package-data"]

        self.assertEqual(
            package_data["split_probe_designer.db"],
            ["asset_schema.sql", "history_schema.sql"],
        )
        self.assertEqual(
            package_data["split_probe_designer.resources.defaults"],
            ["design_search_defaults.json"],
        )

    def test_declared_runtime_resources_exist_in_the_source_tree(self) -> None:
        required_paths = (
            REPO_ROOT / "src/split_probe_designer/db/asset_schema.sql",
            REPO_ROOT / "src/split_probe_designer/db/history_schema.sql",
            REPO_ROOT
            / "src/split_probe_designer/resources/defaults/design_search_defaults.json",
        )

        for path in required_paths:
            with self.subTest(path=path):
                self.assertTrue(path.is_file())
                self.assertGreater(path.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
