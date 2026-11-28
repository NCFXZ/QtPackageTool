# SPDX-License-Identifier: GPL-3.0-or-later
"""Wheel input, bounded motion, and unchanged terminal menu rendering."""

import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QAction, QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget
from qfluentwidgets import RoundMenu as FluentRoundMenu
from qfluentwidgets.components.widgets.menu import MenuAnimationType
from UI.ui_motion import (
    ComboBox, DropDownPushButton, ListWidget, MENU_DURATION, RoundMenu,
    SCROLL_DURATION, ScrollArea, SplitPushButton, TableWidget,
)


class MotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.area = ScrollArea()
        self.area.resize(240, 180)
        self.area.setWidgetResizable(True)
        content = QWidget()
        content.setMinimumSize(700, 3000)
        self.area.setWidget(content)
        self.area.show()
        self.app.processEvents()
        for bar in (self.area.horizontalScrollBar(), self.area.verticalScrollBar()):
            bar.setSingleStep(20)
        self.lines = patch("UI.ui_motion.QApplication.wheelScrollLines", return_value=3)
        self.lines.start()
        self.addCleanup(self.lines.stop)

    def tearDown(self):
        self.area.hide()
        self.area.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def wheel(self, angle=QPoint(), pixels=QPoint(), modifiers=Qt.KeyboardModifier.NoModifier,
              phase=Qt.ScrollPhase.NoScrollPhase):
        viewport = self.area.viewport()
        pos = QPointF(30, 30)
        event = QWheelEvent(pos, QPointF(viewport.mapToGlobal(pos.toPoint())), pixels, angle,
                            Qt.MouseButton.NoButton, modifiers, phase, False)
        self.app.sendEvent(viewport, event)
        return event

    def finish(self):
        motion = self.area.motion
        for axis in motion.axes:
            if axis.active:
                axis.advance(axis.start + SCROLL_DURATION + .01)
        motion._stop_if_idle()

    def test_wheel_responds_in_input_event_and_respects_system_lines(self):
        self.wheel(QPoint(0, -120))
        self.assertGreater(self.area.verticalScrollBar().value(), 0)
        self.assertEqual(self.area.motion.axes[1].target, 60)
        self.finish()
        self.assertEqual(self.area.verticalScrollBar().value(), 60)
        self.assertFalse(self.area.motion.timer.isActive())

    def test_high_resolution_angles_accumulate_without_rounding_loss(self):
        for _ in range(4):
            self.wheel(QPoint(0, -30))
        self.finish()
        self.assertEqual(self.area.verticalScrollBar().value(), 60)

    def test_subpixel_angles_and_direct_fractional_input_keep_remainders(self):
        self.area.verticalScrollBar().setSingleStep(1)
        with patch("UI.ui_motion.QApplication.wheelScrollLines", return_value=1):
            for _ in range(120):
                self.wheel(QPoint(0, -1))
        self.finish()
        self.assertEqual(self.area.verticalScrollBar().value(), 1)
        axis = self.area.motion.axes[1]
        axis.bar.setValue(100)
        for _ in range(5):
            axis.scroll(.2, time.monotonic(), 8, direct=True)
        self.assertEqual(axis.bar.value(), 101)

    def test_zero_system_lines_stops_and_does_not_move(self):
        self.area.verticalScrollBar().setValue(100)
        with patch("UI.ui_motion.QApplication.wheelScrollLines", return_value=0):
            event = self.wheel(QPoint(0, -120))
        self.assertFalse(event.isAccepted())
        self.assertEqual(self.area.verticalScrollBar().value(), 100)
        self.assertFalse(self.area.motion.timer.isActive())

    def test_pixel_only_and_diagonal_gestures_follow_device_without_tail(self):
        self.area.horizontalScrollBar().setValue(100)
        self.area.verticalScrollBar().setValue(100)
        event = self.wheel(QPoint(0, 120), QPoint(7, -13))
        self.assertTrue(event.isAccepted())
        self.assertEqual(self.area.horizontalScrollBar().value(), 93)
        self.assertEqual(self.area.verticalScrollBar().value(), 113)
        self.assertFalse(self.area.motion.timer.isActive())

    def test_reversal_discards_old_destination_and_moves_immediately(self):
        self.area.verticalScrollBar().setValue(500)
        self.wheel(QPoint(0, -120))
        axis = self.area.motion.axes[1]
        axis.advance(axis.start + .08)
        previous = self.area.verticalScrollBar().value()
        self.wheel(QPoint(0, 120))
        self.assertLess(self.area.verticalScrollBar().value(), previous)
        self.assertEqual(axis.target, previous - 60)
        self.finish()
        self.assertEqual(self.area.verticalScrollBar().value(), previous - 60)

    def test_burst_has_one_bounded_target_and_elapsed_time_finishes_after_stall(self):
        for _ in range(100):
            self.wheel(QPoint(0, -120))
        axis = self.area.motion.axes[1]
        self.assertEqual(axis.target, self.area.verticalScrollBar().maximum())
        self.finish()
        self.assertEqual(self.area.verticalScrollBar().value(), self.area.verticalScrollBar().maximum())
        self.assertFalse(self.area.motion.timer.isActive())

    def test_external_drag_and_hide_cancel_old_motion(self):
        self.wheel(QPoint(0, -120))
        self.area.verticalScrollBar().setValue(300)
        self.assertFalse(self.area.motion.timer.isActive())
        self.finish()
        self.assertEqual(self.area.verticalScrollBar().value(), 300)
        self.wheel(QPoint(0, -120))
        self.area.hide()
        self.assertFalse(self.area.motion.timer.isActive())

    def test_boundary_is_not_swallowed_and_shift_uses_horizontal_axis(self):
        event = self.wheel(QPoint(0, 120))
        self.assertFalse(event.isAccepted())
        self.wheel(QPoint(0, -120), modifiers=Qt.KeyboardModifier.ShiftModifier)
        self.finish()
        self.assertEqual(self.area.horizontalScrollBar().value(), 60)
        self.assertEqual(self.area.verticalScrollBar().value(), 0)

    def test_refresh_rate_sets_precise_timer_interval(self):
        with patch("UI.ui_motion._frame_interval", return_value=8):
            self.wheel(QPoint(0, -120))
        self.assertEqual(self.area.motion.timer.interval(), 8)
        self.assertEqual(self.area.motion.timer.timerType(), Qt.TimerType.PreciseTimer)

    def _assert_menu_terminal_matches_original(self, kind):
        menus = [FluentRoundMenu(parent=self.area), RoundMenu(parent=self.area)]
        with patch("UI.ui_motion.QCursor.pos", return_value=QPoint(-10000, -10000)):
            for menu in menus:
                for text in ("First", "Second", "Disabled"):
                    menu.addAction(QAction(text, menu))
                menu.exec(QPoint(120, 100), aniType=kind)
            menus[0].aniManager.ani.pause()
            menus[0].aniManager.ani.setCurrentTime(250)
            menus[1].aniManager.started = time.monotonic() - MENU_DURATION - .01
            menus[1].aniManager._tick()
            self.app.processEvents()
            self.assertEqual(menus[0].geometry(), menus[1].geometry())
            self.assertEqual(menus[0].mask(), menus[1].mask())
            self.assertEqual(menus[0].grab().toImage(), menus[1].grab().toImage())
        for menu in menus:
            menu.close()
            menu.deleteLater()

    def test_menu_terminal_pixels_and_geometry_match_original(self):
        self._assert_menu_terminal_matches_original(MenuAnimationType.DROP_DOWN)

    def test_pullup_menu_terminal_pixels_and_geometry_match_original(self):
        self._assert_menu_terminal_matches_original(MenuAnimationType.PULL_UP)

    def test_menu_hide_stops_position_and_scroll_timers(self):
        menu = RoundMenu(parent=self.area)
        menu.addAction(QAction("First", menu))
        menu.exec(QPoint(120, 100))
        self.assertTrue(menu.aniManager.timer.isActive())
        menu.hide()
        self.assertFalse(menu.aniManager.timer.isActive())
        self.assertFalse(menu.view.motion.timer.isActive())
        menu.deleteLater()

    def test_menu_stationary_pointer_hover_tracks_real_item_and_selection_works(self):
        combo = ComboBox(self.area)
        combo.addItems(("First", "Disabled", "Last"))
        combo.setItemEnabled(1, False)
        combo.show()
        combo._showComboMenu()
        menu = combo.dropMenu
        menu.aniManager.started = time.monotonic() - MENU_DURATION - .01
        menu.aniManager._tick()
        self.app.processEvents()
        item = menu.view.item(2)
        position = menu.view.visualItemRect(item).center()
        global_position = menu.view.viewport().mapToGlobal(position)
        with patch("UI.ui_motion.QCursor.pos", return_value=global_position):
            menu.aniManager._sync_hover()
        self.assertIs(menu.lastHoverItem, item)
        disabled = menu.view.visualItemRect(menu.view.item(1)).center()
        QTest.mouseClick(menu.view.viewport(), Qt.MouseButton.LeftButton, pos=disabled)
        self.assertEqual(combo.currentIndex(), 0)
        QTest.mouseClick(menu.view.viewport(), Qt.MouseButton.LeftButton, pos=position)
        self.assertEqual(combo.currentIndex(), 2)
        self.assertFalse(menu.isVisible())

    def test_nested_list_and_table_use_their_scroll_delegate_and_keep_short_bar_animation(self):
        for widget in (ListWidget(self.area), TableWidget(self.area)):
            delegate = getattr(widget, "scrollDelegate", getattr(widget, "scrollDelagate", None))
            self.assertIs(widget.motion.axes[1].overlay, delegate.vScrollBar)
            self.assertEqual(delegate.vScrollBar.duration, 160)
            self.assertEqual(delegate.hScrollBar.duration, 160)

    def test_dropdown_and_split_arrows_use_continuous_short_return(self):
        for widget in (DropDownPushButton("More", self.area), SplitPushButton("Files", self.area)):
            arrow = getattr(widget, "arrowAni", None) or widget.dropButton.arrowAni
            arrow._onRelease(None)
            self.assertEqual(arrow.ani.duration(), 120)

    def test_combo_arrow_retargets_without_jumps_or_elastic_overshoot(self):
        combo = ComboBox(self.area)
        arrow = combo.arrowAni
        arrow._onPress(None)
        arrow.ani.pause()
        arrow.ani.setCurrentTime(40)
        current = arrow.y
        arrow._onRelease(None)
        self.assertEqual(arrow.y, current)
        self.assertEqual(arrow.ani.duration(), 120)
        arrow.ani.pause()
        positions = []
        for value in (0, 30, 60, 120):
            arrow.ani.setCurrentTime(value)
            positions.append(arrow.y)
        self.assertEqual(positions, sorted(positions, reverse=True))
        self.assertEqual(positions[-1], 0)
        self.assertGreaterEqual(min(positions), 0)


if __name__ == "__main__":
    unittest.main()
