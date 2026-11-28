# SPDX-License-Identifier: GPL-3.0-or-later
"""Action columns keep complete icon/text budgets after effective font changes."""

import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication, QLineEdit, QWidget
from qfluentwidgets import PushButton
from UI import ui_layout_settings as ls, ui_icons as icons
from UI.ui_about import AboutUI
from UI.ui_package_project import QtPackageProjectUI
from UI.ui_project_tools import ToolchainDialog


class ActionFontWidthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(1180, 800)

    def tearDown(self):
        self.parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def font(self, widget, pixels):
        name = widget.objectName() or f"fontBudget{id(widget)}"
        widget.setObjectName(name)
        widget.setStyleSheet(widget.styleSheet() + f"\n#{name} {{ font-size: {pixels}px; }}")
        widget.ensurePolished()
        self.app.processEvents()
        self.assertEqual(widget.font().pixelSize(), pixels)

    def test_shared_column_refits_icons_and_followers_and_reuses_one_observer(self):
        first = PushButton(icons.RESCAN_TOOLCHAINS, "重新扫描工具链", self.parent)
        second = PushButton(icons.BROWSE, "Browse...", self.parent)
        follower = QLineEdit(self.parent)
        for _ in range(3):
            ls.fit_action_width(first, second, followers=(follower,))
        self.assertEqual(len(first._action_width_groups), 1)
        original_width = first.width()
        self.font(first, 18)
        self.assertGreater(first.width(), ls.ACTION_WIDTH)
        self.assertEqual({first.width(), second.width(), follower.width()}, {first.width()})
        self.assertGreaterEqual(first.width(), ls.action_button_width(first))
        self.font(first, 14)
        self.assertEqual(first.width(), original_width)
        self.assertEqual(first.width(), max(ls.ACTION_WIDTH, ls.action_button_width(first), ls.action_button_width(second)))

    def test_toolchain_compact_check_and_module_keep_the_existing_total_column(self):
        dialog = ToolchainDialog(parent=self.parent)
        self.font(dialog.check_button, 18)
        self.assertGreaterEqual(dialog.check_button.width(), ls.action_button_width(dialog.check_button))
        self.assertEqual(dialog.check_button.width() + ls.CONTROL_SPACING + dialog.module.width(), ls.FORM_FIELD_WIDTH)
        self.font(dialog.rescan_button, 18)
        self.assertGreaterEqual(dialog.rescan_button.width(), ls.action_button_width(dialog.rescan_button))

    def test_about_and_packaging_action_groups_track_font_changes(self):
        about = AboutUI("1.1.0", "2026/11/28")
        about.setParent(self.parent)
        page = QtPackageProjectUI()
        page.setParent(self.parent)
        for button in (about.github_button, about.update_check_button):
            self.font(button, 18)
        self.assertEqual(about.github_button.width(), about.update_check_button.width())
        self.assertGreaterEqual(about.github_button.width(), ls.action_button_width(about.github_button))
        self.assertGreaterEqual(about.update_check_button.width(), about.update_panel.preferred_action_width())
        buttons = (page.check_button, page.package_start_button, page.package_stop_button, page.package_folder_button)
        for button in buttons:
            self.font(button, 18)
        self.assertEqual(len({button.width() for button in buttons}), 1)
        for button in buttons:
            self.assertGreaterEqual(button.width(), ls.action_button_width(button))


if __name__ == "__main__":
    unittest.main()
