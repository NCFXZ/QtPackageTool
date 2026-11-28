# SPDX-License-Identifier: GPL-3.0-or-later
"""Responsive input and elapsed-time motion with the existing Fluent widgets."""

import math
import time
from html import escape

from PyQt6 import sip
from PyQt6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPointF, Qt, QTimer
from PyQt6.QtGui import QCursor, QMouseEvent, QRegion
from PyQt6.QtWidgets import QApplication
from qfluentwidgets import (
    ComboBox as FluentComboBox, EditableComboBox as FluentEditableComboBox,
    RoundMenu as FluentRoundMenu, ScrollArea as FluentScrollArea,
    SmoothScrollArea as FluentSmoothScrollArea, ListWidget as FluentListWidget,
    TableWidget as FluentTableWidget, DropDownPushButton as FluentDropDownPushButton,
    SplitPushButton as FluentSplitPushButton,
)
from qfluentwidgets.common.animation import TranslateYAnimation
from qfluentwidgets.components.widgets.combo_box import ComboBoxMenu as FluentComboBoxMenu
from qfluentwidgets.components.widgets.menu import MenuAnimationManager, MenuAnimationType, PullUpMenuAnimationManager


SCROLL_DURATION = 0.16
MENU_DURATION = 0.16


def _frame_interval(widget):
    screen = widget.screen() or QApplication.primaryScreen()
    rate = screen.refreshRate() if screen else 60
    rate = rate if math.isfinite(rate) and rate > 0 else 60
    return max(4, round(1000 / min(240, max(30, rate))))


def _out_cubic(progress):
    return 1 - (1 - min(1.0, max(0.0, progress))) ** 3


class _ScrollAxis:
    def __init__(self, bar, overlay, idle):
        self.bar, self.overlay, self.idle = bar, overlay, idle
        self.target = float(bar.value())
        self.pixel_remainder = 0.0
        self.active = self.writing = False
        bar.valueChanged.connect(self._external_value)
        bar.rangeChanged.connect(self._range_changed)
        bar.sliderPressed.connect(self.stop)

    def _external_value(self, value):
        if not self.writing:
            self.stop()

    def _range_changed(self, minimum, maximum):
        target = min(maximum, max(minimum, self.target))
        if target != self.target:
            self.target = target
            self.start, self.origin = time.monotonic(), self.bar.value()
            self.active = abs(target - self.origin) >= .5
            self.idle()

    def stop(self, preserve_fraction=False):
        self.active = False
        self.target = float(self.bar.value())
        if not preserve_fraction:
            self.pixel_remainder = 0.0
        self.idle()

    def _write(self, value):
        self.writing = True
        try:
            self.bar.setValue(round(value))
            if self.overlay is not None:
                self.overlay.resetValue(self.bar.value())
        finally:
            self.writing = False

    def scroll(self, distance, now, frame_interval, direct=False):
        if not distance:
            return False
        if self.overlay is not None:
            self.overlay.ani.stop()
        if direct:
            self.stop(preserve_fraction=True)
            distance += self.pixel_remainder
        else:
            self.pixel_remainder = 0.0
        # A reversal discards the unfinished old direction, rather than making
        # the new input wait for an opposite-direction queue to drain.
        origin = self.bar.value() if distance * (self.target - self.bar.value()) < 0 else self.target
        target = min(self.bar.maximum(), max(self.bar.minimum(), origin + distance))
        if target == self.bar.value() and target == self.target:
            return False
        self.target = target
        if direct:
            self._write(target)
            self.pixel_remainder = target - self.bar.value()
            self.target = float(self.bar.value())
            return True
        self.origin = self.bar.value()
        self.start = now - frame_interval / 1000
        self.active = abs(target - self.origin) >= .5
        if self.active:
            self.advance(now)
        return True

    def advance(self, now):
        if not self.active:
            return
        progress = (now - self.start) / SCROLL_DURATION
        self._write(self.origin + (self.target - self.origin) * _out_cubic(progress))
        if progress >= 1:
            self.active = False


class ScrollMotion(QObject):
    """One bounded destination per axis; pixel gestures follow the device directly."""

    def __init__(self, area):
        super().__init__(area)
        self.area = area
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        delegate = next((getattr(area, name) for name in ("scrollDelagate", "scrollDelegate", "delegate")
                         if hasattr(getattr(area, name, None), "verticalSmoothScroll")), None)
        if delegate is not None:
            # Retain the Fluent bars/policies, but replace its wheel-only filter.
            area.viewport().removeEventFilter(delegate)
            for name in ("verticalSmoothScroll", "horizonSmoothScroll"):
                smooth = getattr(delegate, name, None)
                if smooth is not None:
                    for engine in (smooth.fixedStepScrollEngine, smooth.adaptiveScrollEngine):
                        engine.smoothMoveTimer.stop()
                        engine.stepsLeftQueue.clear()
        self.axes = (
            _ScrollAxis(area.horizontalScrollBar(), getattr(delegate, "hScrollBar", None), self._stop_if_idle),
            _ScrollAxis(area.verticalScrollBar(), getattr(delegate, "vScrollBar", None), self._stop_if_idle),
        )
        for axis in self.axes:
            if axis.overlay is not None:
                axis.overlay.setScrollAnimation(round(SCROLL_DURATION * 1000), QEasingCurve.Type.OutCubic)
        area.viewport().installEventFilter(self)
        area.installEventFilter(self)

    def _stop_if_idle(self):
        if hasattr(self, "axes") and not any(axis.active for axis in self.axes):
            self.timer.stop()

    def stop(self, preserve_fraction=False):
        for axis in self.axes:
            axis.stop(preserve_fraction)
        self.timer.stop()

    def _tick(self):
        now = time.monotonic()
        for axis in self.axes:
            axis.advance(now)
        self._stop_if_idle()

    def eventFilter(self, watched, event):
        if watched is self.area and event.type() == QEvent.Type.Hide:
            self.stop()
        if event.type() == QEvent.Type.Wheel and watched is self.area.viewport():
            pixels, angles = event.pixelDelta(), event.angleDelta()
            direct = not pixels.isNull()
            delta = pixels if direct else angles
            if delta.isNull():
                if event.phase() == Qt.ScrollPhase.ScrollEnd:
                    self.stop()
                return False
            values = [delta.x(), delta.y()]
            if not direct and event.modifiers() & Qt.KeyboardModifier.ShiftModifier and not values[0]:
                values = [values[1], 0]
            interval = _frame_interval(self.area)
            now, handled = time.monotonic(), False
            if direct:
                self.stop(preserve_fraction=True)
            lines = QApplication.wheelScrollLines()
            if not direct and lines == 0:
                self.stop()
                event.ignore()
                return True
            for axis, value in zip(self.axes, values):
                distance = -value
                if not direct:
                    unit = (axis.bar.pageStep() if lines < 0 or lines > 100
                            or event.modifiers() & Qt.KeyboardModifier.ControlModifier
                            else min(axis.bar.pageStep(), axis.bar.singleStep() * lines))
                    distance = -value / 120 * unit
                handled = axis.scroll(distance, now, interval, direct) or handled
            if any(axis.active for axis in self.axes):
                self.timer.start(interval)
            else:
                self.timer.stop()
            event.setAccepted(handled)
            return handled
        return False


class ScrollArea(FluentScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.motion = ScrollMotion(self)


class SmoothScrollArea(FluentSmoothScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.motion = ScrollMotion(self)


class ListWidget(FluentListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.motion = ScrollMotion(self)


class TableWidget(FluentTableWidget):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.motion = ScrollMotion(self)


class _MenuMotion(QObject):
    def __init__(self, menu, kind):
        super().__init__(menu)
        self.menu, self.kind = menu, kind
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self._hover_row = None

    def exec(self, position):
        geometry = PullUpMenuAnimationManager if self.kind == MenuAnimationType.PULL_UP else MenuAnimationManager
        self.end = geometry._endPosition(self, position)
        self.offset = QPoint(0, 12 if self.kind == MenuAnimationType.PULL_UP else -12)
        self.started = time.monotonic()
        self._tick()
        self.timer.start(_frame_interval(self.menu))

    def stop(self):
        self.timer.stop()

    def _tick(self):
        progress = min(1.0, (time.monotonic() - self.started) / MENU_DURATION)
        remaining = 1 - _out_cubic(progress)
        self.menu.move(self.end + QPoint(0, round(self.offset.y() * remaining)))
        width, height = MenuAnimationManager._menuSize(self)
        y = self.end.y() - self.menu.y()
        self.menu.setMask(QRegion(0, y, width, height - (28 if self.kind == MenuAnimationType.PULL_UP else 0)))
        self._sync_hover()
        if progress >= 1:
            self.timer.stop()

    def _sync_hover(self):
        # Moving a popup under a stationary pointer only changes hover when it
        # crosses an item. Do not invalidate and blur the full menu every frame.
        view = self.menu.view
        position = view.viewport().mapFromGlobal(QCursor.pos())
        row = view.indexAt(position).row() if view.viewport().rect().contains(position) else -1
        if row != self._hover_row and self.menu.isVisible():
            self._hover_row = row
            event = QMouseEvent(QEvent.Type.MouseMove, QPointF(position), QPointF(QCursor.pos()),
                                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(view.viewport(), event)


class _MenuMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.view.motion = ScrollMotion(self.view)

    def exec(self, pos, ani=True, aniType=MenuAnimationType.DROP_DOWN):
        if ani and aniType in (MenuAnimationType.DROP_DOWN, MenuAnimationType.PULL_UP):
            if isinstance(self.aniManager, _MenuMotion):
                self.aniManager.stop()
                self.aniManager.deleteLater()
            self.aniManager = _MenuMotion(self, aniType)
            self.aniManager.exec(pos)
            self.show()
            if self.isSubMenu:
                self.menuItem.setSelected(True)
            return
        return super().exec(pos, ani, aniType)

    def hideEvent(self, event):
        if isinstance(self.aniManager, _MenuMotion):
            self.aniManager.stop()
        self.view.motion.stop()
        super().hideEvent(event)


class RoundMenu(_MenuMixin, FluentRoundMenu):
    pass


class ComboBoxMenu(_MenuMixin, FluentComboBoxMenu):
    def exec(self, pos, ani=True, aniType=MenuAnimationType.DROP_DOWN):
        self.view.adjustSize(pos, aniType)
        self.adjustSize()
        for index in range(self.view.count()):
            item = self.view.item(index)
            action = item.data(Qt.ItemDataRole.UserRole)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, action.text())
            if item.sizeHint().width() > self.view.width() and not item.toolTip():
                # A menu is clamped to the screen width. Preserve long names
                # without interpreting profile/preset text as rich markup.
                item.setToolTip("<qt>" + escape(action.text()).replace("\n", "<br>") + "</qt>")
        return super().exec(pos, ani, aniType)


class _ArrowMotion(TranslateYAnimation):
    def _move(self, target, duration):
        self.ani.stop()
        self.ani.setStartValue(self.y)
        self.ani.setEndValue(target)
        self.ani.setDuration(duration)
        self.ani.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.ani.start()

    def _onPress(self, event):
        self._move(self.maxOffset, 80)

    def _onRelease(self, event):
        self._move(0, 120)


class ComboBox(FluentComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        _install_arrow(self)

    def _createComboMenu(self):
        return ComboBoxMenu(self)

    def keyPressEvent(self, event):
        if not _keyboard_combo(self, event, editable=False):
            super().keyPressEvent(event)


class EditableComboBox(FluentEditableComboBox):
    def _createComboMenu(self):
        return ComboBoxMenu(self)

    def keyPressEvent(self, event):
        if not _keyboard_combo(self, event, editable=True):
            super().keyPressEvent(event)


def _keyboard_combo(combo, event, *, editable):
    key, modifiers = event.key(), event.modifiers()
    opening = ((key == Qt.Key.Key_F4 and modifiers == Qt.KeyboardModifier.NoModifier)
               or (key == Qt.Key.Key_Down and modifiers == Qt.KeyboardModifier.AltModifier)
               or (key == Qt.Key.Key_Space and not editable and modifiers == Qt.KeyboardModifier.NoModifier))
    if not opening:
        return False
    if not event.isAutoRepeat():
        menu = combo.dropMenu
        if menu is not None and not sip.isdeleted(menu) and menu.isVisible():
            combo._closeComboMenu()
        else:
            # The Windows mouse-close guard can retain a hidden/deleted menu.
            # Keyboard reopening has no corresponding mouse-release event.
            combo.dropMenu = None
            combo._showComboMenu()
            menu = combo.dropMenu
            if menu is not None:
                menu.view.itemActivated.connect(menu._onItemClicked)
                menu.view.setFocus(Qt.FocusReason.PopupFocusReason)
    event.accept()
    return True


def _install_arrow(widget):
    original = widget.arrowAni
    if isinstance(original, _ArrowMotion):
        return
    original.ani.stop()
    widget.removeEventFilter(original)
    original.deleteLater()
    widget.arrowAni = _ArrowMotion(widget)


class DropDownPushButton(FluentDropDownPushButton):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _install_arrow(self)


class SplitPushButton(FluentSplitPushButton):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _install_arrow(self.dropButton)
