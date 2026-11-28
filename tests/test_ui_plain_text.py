# SPDX-License-Identifier: GPL-3.0-or-later
"""Untrusted diagnostic content is displayed literally in plain-text labels."""

import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtWidgets import QApplication, QWidget
from qfluentwidgets import CaptionLabel
from build.options import BuildOptions
from UI.ui_build_options import BuildOptionsDialog, QMAKE, set_caption, set_status
from UI.ui_layout_settings import ElidedCaptionLabel, ElidedLabel


class PlainTextDiagnosticsTests(unittest.TestCase):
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

    def test_dynamic_captions_and_status_do_not_interpret_diagnostic_markup(self):
        value = '<b>project output</b> <img src="file:///untrusted-image.png"> & text'
        for setter in (set_caption, set_status):
            label = CaptionLabel(parent=self.parent)
            setter(label, value)
            self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)
            self.assertEqual(label.text(), value)

    def test_validation_errors_keep_their_literal_content(self):
        dialog = BuildOptionsDialog(BuildOptions(), parent=self.parent, kind=QMAKE)
        value = '<a href="https://invalid.example">untrusted tool output</a>'
        dialog._show_error(value)
        self.assertEqual(dialog.error_label.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(dialog.error_label.text(), value)
        self.assertFalse(dialog.error_label.isHidden())

    def test_elided_values_keep_literal_text_and_full_accessible_name(self):
        value = '<b>Project</b> & <img src="file:///untrusted-image.png">'
        for cls in (ElidedLabel, ElidedCaptionLabel):
            label = cls(self.parent)
            label.setText(value)
            self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)
            self.assertEqual(label.text(), value)
            self.assertEqual(label.accessibleName(), value)


if __name__ == "__main__":
    unittest.main()
