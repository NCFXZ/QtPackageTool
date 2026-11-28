# SPDX-License-Identifier: GPL-3.0-or-later
"""Keyboard selection and safe long-item inspection use the existing combo menu."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget
from UI.ui_motion import ComboBox, EditableComboBox


class ComboKeyboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(700, 500)
        self.parent.show()
        self.combos = []

    def tearDown(self):
        for combo in self.combos:
            menu = combo.dropMenu
            if menu is not None and not sip.isdeleted(menu):
                menu.close()
        self.parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def combo(self, cls):
        combo = cls(self.parent)
        combo.resize(320, 32)
        combo.addItems(("Release", "Disabled", "Debug"))
        combo.setItemEnabled(1, False)
        combo.show()
        self.combos.append(combo)
        self.app.processEvents()
        return combo

    def test_noneditable_keyboard_open_skip_disabled_and_commit_once(self):
        for key, modifiers in ((Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier),
                               (Qt.Key.Key_F4, Qt.KeyboardModifier.NoModifier),
                               (Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)):
            combo = self.combo(ComboBox)
            activated = []
            combo.activated.connect(activated.append)
            QTest.keyClick(combo, key, modifiers)
            menu = combo.dropMenu
            self.assertTrue(menu.isVisible())
            QTest.keyClick(menu.view, Qt.Key.Key_Down)
            self.assertEqual(menu.view.currentRow(), 2)
            QTest.keyClick(menu.view, Qt.Key.Key_Return)
            self.app.processEvents()
            self.assertEqual(combo.currentText(), "Debug")
            self.assertEqual(activated, [2])

    def test_editable_space_stays_text_and_windows_retained_menu_can_reopen(self):
        combo = self.combo(EditableComboBox)
        original = combo.text()
        QTest.keyClick(combo, Qt.Key.Key_Space)
        self.assertEqual(combo.text(), original + " ")
        self.assertIsNone(combo.dropMenu)
        QTest.keyClick(combo, Qt.Key.Key_F4)
        menu = combo.dropMenu
        self.assertTrue(menu.isVisible())
        # Windows may keep the closed-menu pointer while the cursor remains
        # over the control; reopening must not dereference a deleted popup.
        with patch.object(combo, "_onDropMenuClosed"):
            menu.close()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        combo.dropMenu = menu
        self.assertTrue(sip.isdeleted(menu))
        QTest.keyClick(combo, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
        self.assertTrue(combo.dropMenu.isVisible())
        QTest.keyClick(combo.dropMenu.view, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertTrue(combo.dropMenu is None or sip.isdeleted(combo.dropMenu) or not combo.dropMenu.isVisible())

    def test_clipped_long_item_has_complete_safe_tooltip_and_roundtrips_unchanged(self):
        combo = self.combo(EditableComboBox)
        value = "build-Windows-MSVC-x64-" * 40 + "<b>literal</b>"
        combo.addItem(value)
        combo.setCurrentIndex(3)
        QTest.keyClick(combo, Qt.Key.Key_F4)
        menu = combo.dropMenu
        item = menu.view.item(3)
        self.assertGreater(item.sizeHint().width(), menu.view.width())
        self.assertEqual(item.data(Qt.ItemDataRole.AccessibleTextRole), value)
        self.assertIn("&lt;b&gt;literal&lt;/b&gt;", item.toolTip())
        self.assertNotIn("<b>literal</b>", item.toolTip())
        self.assertFalse(menu.view.item(0).toolTip())
        QTest.keyClick(menu.view, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(combo.text(), value)
        self.assertEqual(combo.currentText(), value)


if __name__ == "__main__":
    unittest.main()
