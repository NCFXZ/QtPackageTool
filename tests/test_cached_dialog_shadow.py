# SPDX-License-Identifier: GPL-3.0-or-later

"""Static shadow invalidation and original Fluent dialog behavior."""

import gc
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PyQt6.QtGui import QColor, QFontDatabase, QImage, QPainter
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QGraphicsDropShadowEffect, QWidget
from PyQt6 import sip
from qfluentwidgets import Theme, setTheme

from build.options import BuildOptions
from UI.ui_build_options import BuildOptionsDialog, QMAKE
from UI.ui_dialog_rendering import CachedShadowMessageBoxBase


if issubclass(BuildOptionsDialog, CachedShadowMessageBoxBase):
    CachedOptions = BuildOptionsDialog
else:
    class CachedOptions(BuildOptionsDialog, CachedShadowMessageBoxBase):
        pass


def opaque_image(widget):
    source = widget.grab()
    image = QImage(source.size(), QImage.Format.Format_RGB32)
    image.setDevicePixelRatio(source.devicePixelRatio())
    image.fill(QColor("#f5f5f5"))
    painter = QPainter(image)
    painter.drawPixmap(QPoint(), source)
    painter.end()
    return image


class CachedDialogShadowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        for name in ("segoeui.ttf", "msyh.ttc"):
            path = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Fonts" / name
            if path.is_file():
                QFontDatabase.addApplicationFont(str(path))

    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(1180, 800)
        self.parent.show()
        self.dialog = CachedOptions(BuildOptions(), parent=self.parent, kind=QMAKE)
        self.dialog.show()
        QTest.qWait(250)

    def tearDown(self):
        if self.dialog is not None and not sip.isdeleted(self.dialog):
            self.dialog.hide()
            self.dialog.deleteLater()
        self.parent.close()
        self.parent.deleteLater()
        self.dialog = None
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gc.collect()
        self.app.processEvents()

    def test_controls_and_scroll_do_not_rebuild_the_shadow(self):
        dialog = self.dialog
        self.assertIsNone(dialog.widget.graphicsEffect())
        self.assertTrue(dialog.windowMask.isVisible())
        self.assertTrue(dialog._shadow_label.isVisible())
        self.assertTrue(dialog._shadow_label.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        revision = dialog._shadow_cache_revision
        dialog._fields["qmake_arguments"].setText("CONFIG+=console")
        bar = dialog.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.app.processEvents()
        dialog._update_shadow()
        self.assertEqual(dialog._shadow_cache_revision, revision)

    def test_geometry_theme_and_shadow_parameters_rebuild(self):
        dialog = self.dialog
        revision = dialog._shadow_cache_revision
        dialog.widget.resize(dialog.widget.width(), dialog.widget.height() - 10)
        self.app.processEvents()
        dialog._update_shadow()
        self.assertGreater(dialog._shadow_cache_revision, revision)
        revision = dialog._shadow_cache_revision
        dialog.setShadowEffect(40, (0, 6), QColor(0, 0, 0, 60))
        self.app.processEvents()
        dialog._update_shadow()
        self.assertGreater(dialog._shadow_cache_revision, revision)
        revision = dialog._shadow_cache_revision
        setTheme(Theme.DARK)
        self.app.processEvents()
        dialog._update_shadow()
        self.assertGreater(dialog._shadow_cache_revision, revision)
        setTheme(Theme.LIGHT)

    def test_device_pixel_ratio_is_part_of_the_cache_key(self):
        dialog = self.dialog
        revision = dialog._shadow_cache_revision
        changed_dpr = dialog.widget.devicePixelRatioF() + 0.25
        with patch.object(dialog.widget, "devicePixelRatioF", return_value=changed_dpr):
            dialog._update_shadow()
            self.assertGreater(dialog._shadow_cache_revision, revision)
            self.assertEqual(dialog._shadow_key[2], changed_dpr)

    def test_pending_cache_timer_is_destroyed_with_the_dialog(self):
        dialog = self.dialog
        dialog._invalidate_shadow()
        self.assertTrue(dialog._shadow_timer.isActive())
        deleted = []
        dialog.destroyed.connect(lambda: deleted.append(True))
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.assertEqual(deleted, [True])
        self.dialog = None

    def test_original_fade_and_completion_remain(self):
        dialog = self.dialog
        dialog.hide()
        dialog.show()
        self.assertIsNotNone(dialog.graphicsEffect())
        QTest.qWait(250)
        self.assertIsNone(dialog.graphicsEffect())
        dialog.reject()
        self.assertIsNotNone(dialog.graphicsEffect())
        self.assertTrue(dialog._shadow_label.isHidden())
        QTest.qWait(140)
        self.assertFalse(dialog.isVisible())

    def test_cached_outer_shadow_matches_live_qt_effect(self):
        dialog = self.dialog
        frame = dialog.widget
        dialog._shadow_label.hide()
        blur, offset, color = dialog._shadow_options
        live = QGraphicsDropShadowEffect(frame)
        live.setBlurRadius(blur)
        live.setOffset(offset)
        live.setColor(color)
        frame.setGraphicsEffect(live)
        baseline = opaque_image(dialog)
        geometry = frame.geometry()
        frame.setGraphicsEffect(None)
        dialog._shadow_label.show()
        actual = opaque_image(dialog)
        self.assertEqual(frame.geometry(), geometry)
        dpr = actual.devicePixelRatio()
        left, top = round(frame.x() * dpr), round(frame.y() * dpr)
        right, bottom = round((frame.x() + frame.width()) * dpr), round((frame.y() + frame.height()) * dpr)
        # Compare the outer shadow, rounded corners and border. Text inside
        # the panel can legitimately use different subpixel rasterization
        # once its dynamic parent effect has been removed.
        delta = []
        corner = round(14 * dpr)
        for y in range(max(0, top - 70), min(actual.height(), bottom + 70)):
            for x in range(max(0, left - 70), min(actual.width(), right + 70)):
                rounded_corner = ((x < left + corner or x >= right - corner)
                                  and (y < top + corner or y >= bottom - corner))
                if left + 2 <= x < right - 2 and top + 2 <= y < bottom - 2 and not rounded_corner:
                    continue
                a, b = baseline.pixelColor(x, y), actual.pixelColor(x, y)
                delta.append(max(abs(a.red()-b.red()), abs(a.green()-b.green()), abs(a.blue()-b.blue())))
        self.assertTrue(delta)
        self.assertLessEqual(sum(delta) / len(delta), 2)
        self.assertLessEqual(sum(value > 8 for value in delta) / len(delta), 0.02)


if __name__ == "__main__":
    unittest.main()
