# SPDX-License-Identifier: GPL-3.0-or-later
"""Height-only reveals for conditional settings, without scaling their cards."""

from PyQt6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, QSize, pyqtProperty, pyqtSignal
from PyQt6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget


SECTION_ANIMATION_DURATION = 200


class AnimatedSection(QWidget):
    """Keep the contents at their natural height and clip the revealed portion.

    The dialog can reserve ``reservedHeight`` once per transition, keeping its
    frame and cached shadow stable while only this section's layout changes.
    """

    transitionStarted = pyqtSignal()
    transitionFinished = pyqtSignal()
    heightChanged = pyqtSignal()

    def __init__(self, *cards: QWidget, indent: int = 0, spacing: int = 0, top_margin: int = 0):
        super().__init__()
        self.content = QWidget(self)
        self._column = QVBoxLayout(self.content)
        self._column.setContentsMargins(indent, top_margin, 0, 0)
        self._column.setSpacing(spacing)
        for card in cards:
            self._column.addWidget(card)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._expanded = True
        self._extent = 0
        self._natural_height = 0
        self._reserved_height = 0
        self._transitioning = False
        self._refreshing = False
        self._animation = QPropertyAnimation(self, b"revealHeight", self)
        self._animation.setDuration(SECTION_ANIMATION_DURATION)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.finished.connect(self._finish)
        self.content.installEventFilter(self)
        self._refresh_geometry()

    @property
    def reservedHeight(self) -> int:
        return self._reserved_height if self._transitioning else self._extent

    @property
    def animating(self) -> bool:
        return self._transitioning

    def setExpanded(self, expanded: bool, *, animate: bool = True) -> None:
        expanded = bool(expanded)
        self._refresh_geometry()
        if expanded == self._expanded and (self._transitioning or expanded == (not self.isHidden())):
            return
        current = self._extent if not self.isHidden() else 0
        self._animation.stop()
        self._expanded = expanded
        target = self._natural_height if expanded else 0
        if not animate or not self.parentWidget() or not self.parentWidget().isVisible() or current == target:
            self._transitioning = False
            self._set_height(target)
            self.setVisible(expanded)
            return
        self._transitioning = True
        self._reserved_height = max(current, target)
        self._set_height(current)
        self.show()
        self._animation.setStartValue(current)
        self._animation.setEndValue(target)
        self.transitionStarted.emit()
        self._animation.start()

    def _get_height(self) -> int:
        return self._extent

    def _set_height(self, height: int) -> None:
        height = max(0, int(height))
        if height == self._extent and self.minimumHeight() == height and self.maximumHeight() == height:
            return
        self._extent = height
        self.setFixedHeight(self._extent)
        self.heightChanged.emit()

    revealHeight = pyqtProperty(int, fget=_get_height, fset=_set_height)

    def sizeHint(self) -> QSize:
        return QSize(self.content.sizeHint().width(), self._extent)

    def minimumSizeHint(self) -> QSize:
        return QSize(self.content.minimumSizeHint().width(), self._extent)

    def _refresh_geometry(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True
        try:
            width = self.width()
            self._natural_height = (self._column.totalHeightForWidth(width) if self._column.hasHeightForWidth()
                                    else self._column.sizeHint().height())
            self.content.setGeometry(0, 0, width, self._natural_height)
            self._column.activate()
            if self._transitioning:
                target = self._natural_height if self._expanded else 0
                self._reserved_height = max(self._reserved_height, target)
                self._animation.setEndValue(target)
            else:
                self._set_height(self._natural_height if self._expanded else 0)
        finally:
            self._refreshing = False

    def _finish(self) -> None:
        self._animation.stop()
        self._transitioning = False
        self._set_height(self._natural_height if self._expanded else 0)
        self.setVisible(self._expanded)
        self.transitionFinished.emit()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self._refresh_geometry()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh_geometry()

    def hideEvent(self, event) -> None:
        # A hidden/closed dialog must not leave a timer changing its layout.
        if self._transitioning:
            self._animation.stop()
            self._transitioning = False
            self._set_height(self._natural_height if self._expanded else 0)
            if not self._expanded:
                self.hide()
            self.transitionFinished.emit()
        super().hideEvent(event)

    def eventFilter(self, watched, event):
        if watched is self.content and event.type() in (
                QEvent.Type.LayoutRequest, QEvent.Type.StyleChange, QEvent.Type.FontChange):
            self._refresh_geometry()
        return super().eventFilter(watched, event)
