# SPDX-License-Identifier: GPL-3.0-or-later
"""Elided labels keep fitting at a fixed width when fonts or styles change."""

import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QApplication, QLabel
from UI.ui_layout_settings import ElidedCaptionLabel, ElidedLabel


class ElidedLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.labels = []

    def tearDown(self):
        for label in self.labels:
            label.hide()
            label.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def label(self, cls):
        label = cls()
        label.resize(180, 50)
        label.setText("Compiler and deployment options with a long descriptive name")
        label.show()
        self.labels.append(label)
        self.app.processEvents()
        return label

    def assert_fits(self, label):
        actual = QLabel.text(label)
        expected = label.fontMetrics().elidedText(label.text(), Qt.TextElideMode.ElideMiddle, label.width())
        self.assertEqual(actual, expected)
        self.assertLessEqual(label.fontMetrics().horizontalAdvance(actual), label.width())
        self.assertEqual(label.width(), 180)

    def test_font_change_reelides_without_needing_a_resize(self):
        for cls in (ElidedLabel, ElidedCaptionLabel):
            label = self.label(cls)
            before = QLabel.text(label)
            font = QFont(label.font())
            font.setPixelSize(25)
            label.setFont(font)
            self.app.processEvents()
            self.assert_fits(label)
            self.assertNotEqual(QLabel.text(label), before)
            font.setPixelSize(9)
            label.setFont(font)
            self.app.processEvents()
            self.assert_fits(label)

    def test_stylesheet_font_changes_keep_elision_current(self):
        for cls in (ElidedLabel, ElidedCaptionLabel):
            label = self.label(cls)
            for size in (25, 9, 18):
                label.setStyleSheet(f"font-size: {size}px")
                self.app.processEvents()
                self.assertEqual(label.font().pixelSize(), size)
                self.assert_fits(label)

    def test_accessible_name_keeps_the_full_text_and_preserves_explicit_names(self):
        for cls in (ElidedLabel, ElidedCaptionLabel):
            label = self.label(cls)
            self.assertNotEqual(QLabel.text(label), label.text())
            self.assertEqual(label.accessibleName(), label.text())
            label.setText("Replacement complete descriptive value")
            self.assertEqual(label.accessibleName(), label.text())
            label.setAccessibleName("Build summary")
            label.setText("A further replacement value")
            self.assertEqual(label.accessibleName(), "Build summary")


if __name__ == "__main__":
    unittest.main()
