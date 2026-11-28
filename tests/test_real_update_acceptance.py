# SPDX-License-Identifier: GPL-3.0-or-later
"""Release QA accepts real increasing versions while rejecting mismatched PEs."""

import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


@unittest.skipUnless(sys.platform == "win32", "Windows release acceptance helper")
class RealUpdateAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1] / "packaging/verify_real_update.py"
        spec = importlib.util.spec_from_file_location("real_update_acceptance", source)
        cls.acceptance = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.acceptance)

    def test_versions_come_from_the_manifests_including_non_patch_upgrades(self):
        for base, target in (("1.0.0", "1.1.0"), ("1.9.9", "2.0.0"), ("1.1.0", "1.1.1")):
            self.assertEqual(self.acceptance.acceptance_versions({"version": base}, {"version": target}),
                             (base, target))

    def test_equal_and_downgrade_versions_are_rejected(self):
        for base, target in (("1.1.0", "1.1.0"), ("1.1.0", "1.0.9"), ("2.0.0", "1.99.99")):
            with self.subTest(base=base, target=target), self.assertRaises(ValueError):
                self.acceptance.acceptance_versions({"version": base}, {"version": target})

    def test_manifest_versions_use_the_production_strict_release_parser(self):
        for value in ("v1.1.0", "1.1", "01.1.0", "1.1.0\n", "1.1.65536", True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.acceptance.acceptance_versions({"version": "1.0.0"}, {"version": value})

    @staticmethod
    def pe_info(version=(1, 1, 0, 0)):
        high, low = (version[0] << 16) | version[1], (version[2] << 16) | version[3]
        return {"FileVersionMS": high, "FileVersionLS": low,
                "ProductVersionMS": high, "ProductVersionLS": low}

    def test_both_numeric_pe_version_resources_must_match_the_manifest(self):
        with patch("win32api.GetFileVersionInfo", return_value=self.pe_info()) as read:
            self.acceptance.require_pe_version(Path("QtPackageTool.exe"), "1.1.0")
        read.assert_called_once_with("QtPackageTool.exe", "\\")
        for field in ("FileVersion", "ProductVersion"):
            info = self.pe_info()
            info[field + "LS"] = 1
            with self.subTest(field=field), patch("win32api.GetFileVersionInfo", return_value=info), self.assertRaises(ValueError):
                self.acceptance.require_pe_version(Path("QtPackageTool.exe"), "1.1.0")

    def test_baseline_version_or_missing_resources_cannot_be_accepted_as_the_target(self):
        with patch("win32api.GetFileVersionInfo", return_value=self.pe_info((1, 0, 0, 0))), self.assertRaises(ValueError):
            self.acceptance.require_pe_version(Path("QtPackageTool.exe"), "1.1.0")
        with patch("win32api.GetFileVersionInfo", side_effect=OSError("No version resources")), self.assertRaises(OSError):
            self.acceptance.require_pe_version(Path("QtPackageTool.exe"), "1.1.0")


if __name__ == "__main__":
    unittest.main()
