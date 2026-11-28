# SPDX-License-Identifier: GPL-3.0-or-later
"""Fade snapshots keep the original pixels while live form changes invalidate them."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6 import sip
from PyQt6.QtCore import QAbstractAnimation, QEasingCurve, QCoreApplication, QEvent, QPoint, Qt, QVariantAnimation
from PyQt6.QtGui import QImage, QPainter, QRegion
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QGraphicsOpacityEffect, QLabel, QWidget
from qfluentwidgets import Theme, setTheme

from build.options import BuildOptions
from UI.ui_build_options import BuildOptionsDialog, QMAKE
from UI.ui_dialog_rendering import _CachedOpacityEffect, _shadow_pixmap
from UI.ui_distribution_options import DistributionOptionsDialog


class DialogFadeCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setCursorFlashTime(0)

    def setUp(self):
        setTheme(Theme.LIGHT)
        self.parent = QWidget()
        self.parent.resize(1180, 800)
        self.parent.show()
        self.dialog = BuildOptionsDialog(BuildOptions(), parent=self.parent, kind=QMAKE)
        self.dialog.show()
        self.animation = self.dialog._fade_animation
        self.animation.pause()
        self.animation.setCurrentTime(100)
        self.app.processEvents()

    def tearDown(self):
        self.parent.hide()
        self.parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        setTheme(Theme.LIGHT)

    def capture(self):
        for _ in range(3):
            self.app.processEvents()
        return self.parent.grab().toImage()

    def assert_matches_live_effect(self):
        for animation in self.dialog.findChildren(QVariantAnimation):
            if animation.state() == QAbstractAnimation.State.Running:
                animation.pause()
        cached = self.dialog.graphicsEffect()
        opacity = cached.opacity()
        actual = self.capture()
        live = QGraphicsOpacityEffect(self.dialog)
        self.dialog.setGraphicsEffect(live)
        live.setOpacity(opacity)
        self.assertEqual(actual, self.capture())

    def test_opacity_only_frames_reuse_the_source_and_preserve_pixels(self):
        effect = self.dialog.graphicsEffect()
        self.assertIsInstance(effect, _CachedOpacityEffect)
        self.capture()
        revision = effect._cache_revision
        for opacity in (0.2, 0.4, 0.7, 0.9):
            effect.setOpacity(opacity)
            self.capture()
            self.assertEqual(effect._cache_revision, revision)
        self.assert_matches_live_effect()

    def test_real_caption_change_without_a_notify_signal_is_visible_during_fade(self):
        effect = self.dialog.graphicsEffect()
        before = self.capture()
        revision = effect._cache_revision
        self.dialog.set_targets_status("Fresh target scan result")
        self.assertNotEqual(before, self.capture())
        self.assertGreater(effect._cache_revision, revision)
        self.assert_matches_live_effect()

    def test_line_edit_change_during_fade_keeps_its_new_value_and_pixels(self):
        effect = self.dialog.graphicsEffect()
        self.capture()
        revision = effect._cache_revision
        self.dialog._fields["qmake_arguments"].setText("CONFIG+=console")
        self.capture()
        self.assertGreater(effect._cache_revision, revision)
        self.assertEqual(self.dialog._fields["qmake_arguments"].text(), "CONFIG+=console")
        self.assert_matches_live_effect()

    def test_visible_progress_ring_animation_invalidates_but_hidden_ring_does_not(self):
        ring = self.dialog._targets_ring
        self.dialog.set_targets_loading(True)
        ring.aniGroup.pause()
        self.capture()
        effect = self.dialog.graphicsEffect()
        revision = effect._cache_revision
        ring.startAngleAni1.setCurrentTime(250)
        self.capture()
        self.assertTrue(effect._live or effect._cache_revision > revision)
        self.dialog.set_targets_loading(False)
        self.capture()
        cache_key = effect._pixmap.cacheKey()
        ring.startAngleAni1.setCurrentTime(400)
        self.assertEqual(effect._pixmap.cacheKey(), cache_key)

    def test_dynamic_new_control_falls_back_to_live_rendering_for_this_fade(self):
        effect = self.dialog.graphicsEffect()
        self.capture()
        label = QLabel("New status", self.dialog.widget)
        label.move(5, 5)
        label.show()
        self.assertTrue(effect._live)
        self.capture()
        label.setText("Updated status")
        self.assert_matches_live_effect()

    def test_lower_dialog_caption_stays_live_under_the_cached_upper_fade(self):
        self.animation.setCurrentTime(200)
        self.capture()
        lower = self.dialog
        upper = DistributionOptionsDialog(BuildOptions(), parent=self.parent)
        upper.show()
        upper._fade_animation.pause()
        upper._fade_animation.setCurrentTime(100)
        self.dialog = upper
        before = self.capture()
        lower.set_targets_status("Updated lower dialog caption")
        self.assertNotEqual(before, self.capture())
        self.assert_matches_live_effect()




    def test_resize_and_theme_refresh_the_snapshot(self):
        effect = self.dialog.graphicsEffect()
        self.capture()
        revision = effect._cache_revision
        self.parent.resize(1280, 880)
        setTheme(Theme.DARK)
        self.capture()
        self.assertTrue(effect._live or effect._cache_revision > revision)
        self.assert_matches_live_effect()

    def test_changed_render_device_ratio_rebuilds_and_preserves_pixels(self):
        effect = self.dialog.graphicsEffect()
        self.capture()
        revision = effect._cache_revision

        def render_at_two():
            image = QImage(self.parent.width() * 2, self.parent.height() * 2, QImage.Format.Format_ARGB32_Premultiplied)
            image.setDevicePixelRatio(2)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            self.parent.render(painter)
            painter.end()
            return image

        actual = render_at_two()
        self.assertGreater(effect._cache_revision, revision)
        opacity = effect.opacity()
        live = QGraphicsOpacityEffect(self.dialog)
        self.dialog.setGraphicsEffect(live)
        live.setOpacity(opacity)
        self.assertEqual(actual, render_at_two())

    def test_quick_cancel_keeps_current_opacity_and_completion(self):
        self.animation.setCurrentTime(60)
        opacity = self.dialog.graphicsEffect().opacity()
        self.dialog.reject()
        self.assertAlmostEqual(self.dialog.graphicsEffect().opacity(), opacity)
        self.assertEqual(self.dialog._fade_animation.duration(), 100)
        QTest.qWait(150)
        self.assertFalse(self.dialog.isVisible())
        self.assertIsNone(self.dialog.graphicsEffect())

    def test_source_watcher_is_reused_without_observing_its_own_opacity_driver(self):
        watcher = self.dialog._source_watcher
        self.dialog.hide()
        self.dialog.show()
        animation = self.dialog._fade_animation
        animation.pause()
        animation.setCurrentTime(50)
        self.assertIs(self.dialog._source_watcher, watcher)
        effect = self.dialog.graphicsEffect()
        self.capture()
        revision = effect._cache_revision
        for moment in (70, 100, 140, 180):
            animation.setCurrentTime(moment)
            self.capture()
            self.assertEqual(effect._cache_revision, revision)

    def test_opening_curve_is_monotonic_bounded_and_eases_into_its_final_frame(self):
        animation = self.animation
        self.assertEqual(animation.duration(), 200)
        self.assertEqual(animation.easingCurve().type(), QEasingCurve.Type.OutCubic)
        samples = []
        for moment in (*range(0, 200, 16), 200):
            animation.setCurrentTime(moment)
            samples.append(float(animation.currentValue()))
        self.assertEqual(samples[0], 0)
        self.assertEqual(samples[-1], 1)
        self.assertTrue(all(0 <= value <= 1 for value in samples))
        self.assertEqual(samples, sorted(samples))
        self.assertGreater(samples[1] - samples[0], samples[-1] - samples[-2])

    def test_hide_and_delete_release_the_snapshot_and_driver(self):
        self.capture()
        effect = self.dialog.graphicsEffect()
        animation = self.dialog._fade_animation
        self.dialog.hide()
        self.assertIsNone(self.dialog.graphicsEffect())
        self.assertIsNone(self.dialog._fade_animation)
        self.dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertTrue(sip.isdeleted(effect))
        self.assertTrue(sip.isdeleted(animation))

    def test_shadow_edge_only_source_matches_full_children_source(self):
        self.animation.setCurrentTime(200)
        self.capture()
        widget = self.dialog.widget
        for theme in (Theme.LIGHT, Theme.DARK):
            setTheme(theme)
            self.capture()
            actual, bounds = _shadow_pixmap(widget, *self.dialog._shadow_options)
            render = widget.render

            def full_children(painter, *args):
                render(painter, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)

            with patch.object(widget, "render", side_effect=full_children):
                expected, expected_bounds = _shadow_pixmap(widget, *self.dialog._shadow_options)
            self.assertEqual(bounds, expected_bounds)
            self.assertEqual(actual.toImage(), expected.toImage())


if __name__ == "__main__":
    unittest.main()
