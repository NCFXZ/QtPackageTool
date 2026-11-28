# SPDX-License-Identifier: GPL-3.0-or-later
"""Switch frames stay bounded and continuous under repeated input."""

import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PyQt6.QtCore import QAbstractAnimation, QCoreApplication, QEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget
from qfluentwidgets import SwitchButton, Theme, setTheme

from UI.ui_control_motion import ResponsiveSwitchButton, VisibleProgressRing


class ControlMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.layout = QVBoxLayout(self.window)
        self.switch = ResponsiveSwitchButton()
        self.layout.addWidget(self.switch)

    def tearDown(self):
        self.window.hide()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        setTheme(Theme.LIGHT)

    def test_hidden_state_snaps_without_running_an_animation(self):
        self.switch.setChecked(True)
        self.assertEqual(self.switch.indicator.sliderX, 25)
        self.assertEqual(self.switch.indicator.slideAni.state(), QAbstractAnimation.State.Stopped)
        self.window.show()
        self.app.processEvents()
        self.assertEqual(self.switch.indicator.sliderX, 25)

    def test_reverse_keeps_the_current_position_and_eases_each_frame(self):
        self.window.show()
        self.app.processEvents()
        changed = []
        self.switch.checkedChanged.connect(changed.append)
        self.switch.setChecked(True)
        animation = self.switch.indicator.slideAni
        animation.pause()
        animation.setCurrentTime(32)
        current = self.switch.indicator.sliderX
        self.assertGreater(current, 5 + 20 * 32 / 120)
        self.switch.setChecked(False)
        self.assertAlmostEqual(self.switch.indicator.sliderX, current)
        animation.pause()
        values = []
        for moment in range(0, animation.duration() + 1, 8):
            animation.setCurrentTime(moment)
            values.append(self.switch.indicator.sliderX)
        animation.setCurrentTime(animation.duration())
        self.assertTrue(all(5 <= value <= 25 for value in values))
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertEqual(self.switch.indicator.sliderX, 5)
        self.assertEqual(changed, [True, False])

    def test_hiding_stops_the_thumb_and_preserves_its_checked_state(self):
        self.window.show()
        self.app.processEvents()
        self.switch.setChecked(True)
        QTest.qWait(20)
        self.window.hide()
        self.assertEqual(self.switch.indicator.slideAni.state(), QAbstractAnimation.State.Stopped)
        self.assertTrue(self.switch.isChecked())
        self.assertEqual(self.switch.indicator.sliderX, 25)

    def test_settled_switch_pixels_match_the_fluent_control(self):
        original = SwitchButton()
        self.layout.addWidget(original)
        self.window.show()
        for theme in (Theme.LIGHT, Theme.DARK):
            setTheme(theme)
            for checked in (False, True):
                self.switch.setChecked(checked)
                original.setChecked(checked)
                QTest.qWait(160)
                self.assertEqual(self.switch.size(), original.size())
                self.assertEqual(self.switch.grab().toImage(), original.grab().toImage())

    def test_hidden_busy_indicators_do_not_keep_animating(self):
        ring = VisibleProgressRing()
        self.layout.addWidget(ring)
        self.assertEqual(ring.aniGroup.state(), QAbstractAnimation.State.Stopped)
        self.window.show()
        QTest.qWait(35)
        self.assertEqual(ring.aniGroup.state(), QAbstractAnimation.State.Running)
        self.window.hide()
        angle = ring.startAngle
        self.assertEqual(ring.aniGroup.state(), QAbstractAnimation.State.Paused)
        QTest.qWait(35)
        self.assertEqual(ring.startAngle, angle)
        self.window.show()
        self.assertEqual(ring.aniGroup.state(), QAbstractAnimation.State.Running)

    def test_explicitly_stopped_busy_indicator_stays_stopped_on_show(self):
        ring = VisibleProgressRing()
        self.layout.addWidget(ring)
        ring.stop()
        self.window.show()
        self.assertEqual(ring.aniGroup.state(), QAbstractAnimation.State.Stopped)
        ring.start()
        self.assertEqual(ring.aniGroup.state(), QAbstractAnimation.State.Running)


if __name__ == "__main__":
    unittest.main()
