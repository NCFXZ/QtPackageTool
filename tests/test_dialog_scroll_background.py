# SPDX-License-Identifier: GPL-3.0-or-later

"""Opaque scroll surfaces preserve pixels and isolate the lower dialog's painting."""

import gc
import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QPropertyAnimation, Qt
from PyQt6.QtGui import QImage
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget
from qfluentwidgets import Theme, setTheme

from build.options import BuildOptions
from UI.ui_build_options import BuildOptionsDialog, QMAKE
from UI.ui_distribution_options import DistributionOptionsDialog


class PaintCounter(QObject):
    def __init__(self, widget):
        super().__init__(widget)
        self.count = 0
        self.area = 0
        widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Paint:
            self.count += 1
            bounds = event.region().boundingRect()
            self.area += bounds.width() * bounds.height()
        return False


class DialogScrollBackgroundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setCursorFlashTime(0)

    def setUp(self):
        setTheme(Theme.LIGHT)
        self.parent = QWidget()
        self.parent.resize(1180, 800)
        self.parent.show()
        self.advanced = BuildOptionsDialog(BuildOptions(), parent=self.parent, kind=QMAKE)
        self.advanced.show()
        QTest.qWait(250)
        self.dialog = DistributionOptionsDialog(BuildOptions(), parent=self.parent)
        self.dialog.show()
        QTest.qWait(250)

    def tearDown(self):
        self.parent.hide()
        self.parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gc.collect()
        setTheme(Theme.LIGHT)
        self.app.processEvents()

    def test_scroll_avoids_full_lower_panel_repaints_and_shadow_rebuilds(self):
        counters = [PaintCounter(widget) for widget in (self.parent, self.advanced.widget, self.dialog.widget)]
        revisions = [dialog._shadow_cache_revision for dialog in (self.advanced, self.dialog)]
        bar = self.dialog.scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        for value in (bar.maximum() // 2, bar.maximum(), 0):
            bar.setValue(value)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.UpdateRequest)
            self.app.processEvents()
        self.assertEqual(counters[0].count, 0)
        self.assertEqual(counters[2].count, 0)
        # The overlay scroll bar may expose a thin strip. The lower dialog's
        # full panel must no longer repaint for each scroll position.
        self.assertLess(counters[1].area, self.dialog.scroll.viewport().width()
                        * self.dialog.scroll.viewport().height() * 3 // 10)
        self.assertEqual([dialog._shadow_cache_revision for dialog in (self.advanced, self.dialog)], revisions)

    def test_surface_pixels_match_transparent_rendering_after_theme_changes(self):
        for theme in (Theme.LIGHT, Theme.DARK, Theme.LIGHT):
            setTheme(theme)
            QTest.qWait(50)
            for dialog in (self.advanced, self.dialog):
                surfaces = (dialog.content, dialog.scroll.viewport())
                brush = dialog.widget.palette().brush(dialog.widget.backgroundRole())
                for surface in surfaces:
                    self.assertTrue(surface.autoFillBackground())
                    self.assertEqual(surface.palette().brush(surface.backgroundRole()), brush)
                    self.assertFalse(surface.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent))
                actual = dialog.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
                for surface in surfaces:
                    surface.setAutoFillBackground(False)
                original = dialog.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
                self.assertEqual(actual, original, (theme, type(dialog).__name__))
                dialog._sync_scroll_backgrounds()

    def test_translucent_background_returns_to_transparent_surfaces(self):
        self.dialog.widget.setStyleSheet("background: rgba(40, 80, 120, 100); border: none;")
        QTest.qWait(50)
        self.assertLess(self.dialog.widget.palette().color(self.dialog.widget.backgroundRole()).alpha(), 255)
        for surface in (self.dialog.content, self.dialog.scroll.viewport()):
            self.assertFalse(surface.autoFillBackground())

    def test_original_fades_render_with_transparent_scroll_surfaces(self):
        dialog = self.dialog
        surfaces = (dialog.content, dialog.scroll.viewport())
        dialog.hide()
        dialog.show()
        effect = dialog.graphicsEffect()
        animation = next(item for item in dialog.findChildren(QPropertyAnimation)
                         if item.targetObject() is effect)
        self.assertEqual(animation.duration(), 200)
        animation.pause()
        animation.setCurrentTime(100)
        self.app.processEvents()
        self.assertTrue(all(not surface.autoFillBackground() for surface in surfaces))
        actual = self.parent.grab().toImage()
        for surface in surfaces:
            surface.setAutoFillBackground(False)
        self.assertEqual(actual, self.parent.grab().toImage())
        animation.resume()
        QTest.qWait(160)
        self.assertTrue(all(surface.autoFillBackground() for surface in surfaces))
        dialog.reject()
        effect = dialog.graphicsEffect()
        animation = next(item for item in dialog.findChildren(QPropertyAnimation)
                         if item.targetObject() is effect)
        self.assertEqual(animation.duration(), 100)
        self.assertTrue(all(not surface.autoFillBackground() for surface in surfaces))
        QTest.qWait(150)
        self.assertFalse(dialog.isVisible())


if __name__ == "__main__":
    unittest.main()
