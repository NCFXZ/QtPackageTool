# SPDX-License-Identifier: GPL-3.0-or-later

"""Dialog construction must not expose unparented controls as temporary windows."""

import gc
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6.QtCore import QCoreApplication, QEvent, QObject
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget

from app.localization import tr
from build.options import BuildOptions
from UI.ui_build_options import BuildOptionsDialog, CMAKE, DEPLOY, QMAKE
from UI.ui_distribution_options import DistributionOptionsDialog
from UI.ui_project_tools import ProfilesDialog, SuggestedFoldersDialog, ToolchainDialog


class WindowShows(QObject):
    def __init__(self):
        super().__init__()
        self.shows = []

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            self.shows.append((type(watched).__name__, watched.objectName(), watched.geometry()))
        return False


class DialogConstructionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(1180, 800)
        self.parent.show()
        self.app.processEvents()
        self.events = WindowShows()
        self.app.installEventFilter(self.events)
        self.dialogs = []

    def tearDown(self):
        self.app.removeEventFilter(self.events)
        for dialog in self.dialogs:
            dialog.hide()
            dialog.deleteLater()
        self.parent.close()
        self.parent.deleteLater()
        self.dialogs.clear()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gc.collect()
        self.app.processEvents()

    def assert_construction_hidden(self, constructor):
        self.events.shows.clear()
        dialog = constructor()
        self.dialogs.append(dialog)
        self.app.processEvents()
        self.assertEqual(self.events.shows, [], "Construction displayed a temporary top-level control")
        self.assertFalse(dialog.isVisible())
        return dialog

    def test_advanced_construction_exposes_no_temporary_window_for_any_kind(self):
        for kind in ("", CMAKE, QMAKE, DEPLOY):
            for selected in ((), ("viewer",)):
                with self.subTest(kind=kind, selected=selected):
                    dialog = self.assert_construction_hidden(
                        lambda: BuildOptionsDialog(BuildOptions(targets=selected), parent=self.parent, kind=kind))
                    if kind != DEPLOY:
                        expected = tr("Previously chosen targets; read again to update the list") if selected else tr(
                            "Reading configures the project once without building it")
                        self.assertEqual(dialog.targets_status.text(), expected)
                        dialog.show()
                        QTest.qWait(250)
                        self.assertTrue(dialog.targets_status.isVisible())
                        self.assertFalse(dialog.targets_status.isWindow())
                        dialog.hide()

    def test_nested_dialog_construction_exposes_no_temporary_window(self):
        store = Mock()
        store.names.return_value = []
        session = {"options": BuildOptions().to_dict()}
        constructors = [
            lambda: DistributionOptionsDialog(BuildOptions(), parent=self.parent),
            lambda: DistributionOptionsDialog(BuildOptions(output_format="inno", runtime_policy="redist"), parent=self.parent),
            lambda: DistributionOptionsDialog(BuildOptions(runtime_policy="app-local"), parent=self.parent),
            lambda: ToolchainDialog(parent=self.parent),
            lambda: SuggestedFoldersDialog(["C:/project/bin"], parent=self.parent),
            lambda: ProfilesDialog(session, parent=self.parent),
        ]
        with patch("UI.ui_project_tools.profiles.ProfileStore", return_value=store):
            for constructor in constructors:
                self.assert_construction_hidden(constructor)


if __name__ == "__main__":
    unittest.main()
