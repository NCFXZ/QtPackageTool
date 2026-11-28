# SPDX-License-Identifier: GPL-3.0-or-later
"""The existing confirmation controls use the same bounded dialog renderer."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QWidget
from qfluentwidgets import MessageBox

from UI.ui_dialog_rendering import CachedMessageBox
from UI import ui_project_tools


class ConfirmationMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(1180, 800)
        self.parent.show()

    def tearDown(self):
        self.parent.hide()
        self.parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_confirmations_keep_the_original_controls_and_settled_geometry(self):
        self.assertIs(ui_project_tools.MessageBox, CachedMessageBox)
        original = MessageBox("Replace profile?", "Replace the saved configuration?", self.parent)
        original.show()
        QTest.qWait(250)
        expected = (original.widget.geometry(), original.yesButton.text(), original.cancelButton.text(),
                    original.titleLabel.text(), original.contentLabel.text())
        original.hide()
        actual = CachedMessageBox("Replace profile?", "Replace the saved configuration?", self.parent)
        actual.show()
        QTest.qWait(250)
        self.assertEqual((actual.widget.geometry(), actual.yesButton.text(), actual.cancelButton.text(),
                          actual.titleLabel.text(), actual.contentLabel.text()), expected)

    def test_accept_cancel_and_reentry_keep_a_single_driver_and_completion(self):
        box = CachedMessageBox("Confirm", "Saved values stay unchanged until confirmed", self.parent)
        finished = []
        box.finished.connect(finished.append)
        box.show()
        QTest.qWait(240)
        watcher = box._source_watcher
        box.yesButton.click()
        QTest.qWait(140)
        self.assertEqual(finished, [QDialog.DialogCode.Accepted])
        self.assertFalse(box.isVisible())
        box.show()
        self.assertIs(box._source_watcher, watcher)
        box.cancelButton.click()
        QTest.qWait(140)
        self.assertEqual(finished, [QDialog.DialogCode.Accepted, QDialog.DialogCode.Rejected])
        self.assertFalse(box.isVisible())
        self.assertIsNone(box.graphicsEffect())
        self.assertIsNone(box._fade_animation)

    def test_long_confirmation_wrapping_is_the_same_for_child_and_native_masks(self):
        self.parent.resize(1645, 980)
        content = 'Delete the saved profile "' + 'Release-Qt6-MSVC-x64-' * 4 + '"? This cannot be undone.'
        original = MessageBox("Delete Profile", content, self.parent)
        original.show()
        QTest.qWait(250)
        expected = (original.contentLabel.text(), original.widget.size())
        original.hide()
        for native in (False, True):
            with patch("UI.ui_dialog_rendering._native_fade_supported", return_value=native):
                actual = CachedMessageBox("Delete Profile", content, self.parent)
            actual.show()
            QTest.qWait(250)
            self.assertEqual(actual.contentLabel.text(), expected[0])
            self.assertEqual(actual.widget.size(), expected[1])
            self.assertLessEqual(actual.widget.width(), self.parent.width())
            actual.hide()
            actual.deleteLater()
        original.deleteLater()

    def test_profile_names_and_content_are_literal_plain_text(self):
        content = 'Delete profile "<b>name</b><img src="file:///untrusted.png">"?'
        actual = CachedMessageBox("<b>Delete Profile</b>", content, self.parent)
        self.assertEqual(actual.titleLabel.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(actual.contentLabel.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(actual.titleLabel.text(), "<b>Delete Profile</b>")
        self.assertIn("<b>name</b>", actual.contentLabel.text())
        self.assertEqual(actual.content, content)
        actual.deleteLater()


if __name__ == "__main__":
    unittest.main()
