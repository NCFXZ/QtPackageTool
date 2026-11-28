# SPDX-License-Identifier: GPL-3.0-or-later

"""Profile, toolchain and suggested-folder dialogs opened from the advanced options."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtWidgets import QApplication, QWidget

from app.profiles import ProfileStore
from build.options import BuildOptions
from toolchains.discovery import Toolchain
from UI.ui_project_tools import ProfilesDialog, SuggestedFoldersDialog, ToolchainDialog


class ProjectToolsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.window.resize(1180, 800)

    def tearDown(self):
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_profile_actions_follow_the_name_and_confirm_destructive_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            session = {"project": str(Path(folder) / "app.pro"), "output": folder, "options": BuildOptions().to_dict()}
            store = ProfileStore(Path(folder) / "profiles.json")
            store.save("Kept", session)
            with patch("app.profiles.ProfileStore", return_value=store):
                dialog = ProfilesDialog(session, self.window)
            self.assertFalse(dialog.save_button.isEnabled() or dialog.delete_button.isEnabled() or dialog.yesButton.isEnabled())
            dialog.names.setText("New")
            self.assertTrue(dialog.save_button.isEnabled())
            self.assertFalse(dialog.delete_button.isEnabled() or dialog.yesButton.isEnabled())
            dialog.names.setText("Kept")
            self.assertTrue(dialog.delete_button.isEnabled() and dialog.yesButton.isEnabled())
            with patch("UI.ui_project_tools._confirm", return_value=False) as confirm:
                dialog._delete()
                dialog._save()
            self.assertEqual(confirm.call_count, 2)
            self.assertEqual(store.names(), ["Kept"])
            with patch("UI.ui_project_tools._confirm", return_value=True):
                dialog._delete()
            self.assertEqual(store.names(), [])
            self.assertEqual(dialog.status.text(), "Profile deleted.")
            self.assertFalse(dialog.delete_button.isEnabled())
            dialog._perform(lambda: store.get("Missing"))
            self.assertFalse(dialog.status.isHidden())
            self.assertNotEqual(dialog.status.text(), "Profile deleted.")

    def test_toolchain_keeps_the_choice_and_offers_only_supported_checks(self):
        compilers = [Toolchain(Path("A/bin"), "x86_64", "11.2"), Toolchain(Path("B/bin"), "x86_64", "13.1")]
        dialog = ToolchainDialog(compilers, compilers[0], self.window)
        self.assertEqual(dialog.selected_compiler(), compilers[0])
        dialog.choice.setCurrentIndex(1)
        # A rescan lists the compilers again without losing the one the user picked.
        dialog.set_compilers(list(reversed(compilers)), compilers[0], ("Core", "Widgets"))
        self.assertEqual(dialog.selected_compiler(), compilers[1])
        self.assertEqual([dialog.module.itemText(index) for index in range(dialog.module.count())], ["Core", "Widgets"])
        requested = []
        dialog.probe_requested.connect(requested.append)
        dialog.module.setCurrentText("Widgets")
        dialog.check_button.click()
        self.assertEqual(requested, ["Widgets"])
        dialog.set_checking(True, "Running")
        self.assertFalse(dialog.check_button.isEnabled() or dialog.rescan_button.isEnabled() or dialog.yesButton.isEnabled())
        dialog.set_checking(False, "Failed", error=True)
        self.assertTrue(dialog.check_button.isEnabled() and dialog.yesButton.isEnabled())
        self.assertEqual(dialog.check_status.text(), "Failed")
        scans = []
        dialog.refresh_requested.connect(lambda: scans.append(True))
        dialog.rescan_button.click()
        self.assertEqual(scans, [True])
        self.assertFalse(dialog.rescan_button.isEnabled() or dialog.check_button.isEnabled())
        dialog.set_scanning(False)
        self.assertTrue(dialog.rescan_button.isEnabled())
        empty = ToolchainDialog([], None, self.window)
        self.assertFalse(empty.yesButton.isEnabled() or empty.check_button.isEnabled())
        self.assertTrue(empty.rescan_button.isEnabled())

    def test_suggested_folders_are_added_only_when_checked(self):
        dialog = SuggestedFoldersDialog(["C:/a", "C:/b"], self.window)
        self.assertFalse(dialog.yesButton.isEnabled())
        dialog.folders.item(1).setCheckState(Qt.CheckState.Checked)
        self.assertTrue(dialog.yesButton.isEnabled())
        self.assertEqual(dialog.selected_folders(), ["C:/b"])


if __name__ == "__main__":
    unittest.main()
