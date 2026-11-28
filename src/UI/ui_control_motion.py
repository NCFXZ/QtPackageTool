# SPDX-License-Identifier: GPL-3.0-or-later
"""Small control transitions that remain continuous when input reverses."""

from PyQt6.QtCore import QAbstractAnimation, QEasingCurve
from qfluentwidgets import IndeterminateProgressRing, SwitchButton


class ResponsiveSwitchButton(SwitchButton):
    """Keep Fluent's switch drawing, with a reversible eased thumb movement."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Replace only the thumb animator; text, checkedChanged, pointer and
        # keyboard handling remain owned by the original Fluent control.
        self.indicator.toggled.disconnect(self.indicator._toggleSlider)
        self.indicator.toggled.connect(self._animate_thumb)
        self.indicator.slideAni.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _animate_thumb(self, checked: bool) -> None:
        indicator = self.indicator
        animation = indicator.slideAni
        current = indicator.sliderX
        target = 25.0 if checked else 5.0
        animation.stop()
        if not self.isVisible() or current == target:
            indicator.sliderX = target
            return
        animation.setStartValue(current)
        animation.setEndValue(target)
        animation.setDuration(max(40, round(120 * abs(target - current) / 20)))
        animation.start()

    def hideEvent(self, event) -> None:
        self.indicator.slideAni.stop()
        self.indicator.sliderX = 25.0 if self.isChecked() else 5.0
        super().hideEvent(event)


class VisibleProgressRing(IndeterminateProgressRing):
    """Keep the existing busy animation asleep while its page is hidden."""

    def __init__(self, parent=None):
        super().__init__(parent, start=False)
        self._spin_requested = True

    def start(self) -> None:
        self._spin_requested = True
        if self.isVisible():
            super().start()

    def stop(self) -> None:
        self._spin_requested = False
        super().stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._spin_requested:
            if self.aniGroup.state() == QAbstractAnimation.State.Paused:
                self.aniGroup.resume()
            else:
                super().start()

    def hideEvent(self, event) -> None:
        if self.aniGroup.state() == QAbstractAnimation.State.Running:
            self.aniGroup.pause()
        super().hideEvent(event)
