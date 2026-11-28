# SPDX-License-Identifier: GPL-3.0-or-later

"""Keep Fluent dialog shadows outside the frequently repainted control tree."""

import math
import re
import sys
import weakref

from PyQt6 import sip
from PyQt6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPropertyAnimation, QRectF, Qt, QTimer, QVariantAnimation
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap, QRegion, QTransform
from PyQt6.QtWidgets import QApplication, QDialog, QGraphicsDropShadowEffect, QGraphicsOpacityEffect, QGraphicsScene, QLabel, QLayout, QWidget
from qfluentwidgets import MessageBox, MessageBoxBase, qconfig
from qfluentwidgets.common.auto_wrap import TextWrap


_OPAQUE = re.compile(b"\xff+")
_PARTIAL = re.compile(b"[\x01-\xfe]")
_NON_OPAQUE = re.compile(b"[^\xff]")


def _native_fade_supported():
    """Keep the QWidget renderer for headless runs and non-Windows platforms."""
    return sys.platform == "win32" and QApplication.platformName() == "windows"


class _FadeSourceWatcher(QObject):
    """Observe a dialog once; outside a fade its callbacks return immediately."""

    _EVENTS = frozenset((
        QEvent.Type.LayoutRequest, QEvent.Type.Resize, QEvent.Type.Move,
        QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.StyleChange,
        QEvent.Type.FontChange, QEvent.Type.PaletteChange, QEvent.Type.EnabledChange,
        QEvent.Type.DynamicPropertyChange, QEvent.Type.FocusIn, QEvent.Type.FocusOut,
        QEvent.Type.Enter, QEvent.Type.Leave, QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseButtonRelease, QEvent.Type.KeyPress, QEvent.Type.KeyRelease,
        QEvent.Type.InputMethod, QEvent.Type.Wheel, QEvent.Type.MouseMove,
        QEvent.Type.HoverMove, QEvent.Type.Timer, QEvent.Type.LanguageChange,
        getattr(QEvent.Type, "ReadOnlyChange", None),
    ))

    def __init__(self, widget):
        super().__init__(widget)
        self._widget = widget
        self._observed = weakref.WeakSet()

    def refresh(self, driver):
        for control in (self._widget, *self._widget.findChildren(QWidget)):
            if control in self._observed:
                continue
            self._observed.add(control)
            control.installEventFilter(self)
            for name in ("textChanged", "valueChanged", "currentIndexChanged", "checkedChanged", "toggled"):
                signal = getattr(control, name, None)
                if signal is not None and hasattr(signal, "connect"):
                    signal.connect(self.invalidate)
        for animation in self._widget.findChildren(QVariantAnimation):
            if animation is not driver and animation not in self._observed:
                self._observed.add(animation)
                animation.valueChanged.connect(self.invalidate)

    def invalidate(self, *args):
        if sip.isdeleted(self._widget):
            return
        effect = self._widget.graphicsEffect()
        if not isinstance(effect, _CachedOpacityEffect) or effect._building:
            return
        sender = self.sender()
        if isinstance(sender, QPropertyAnimation):
            sender = sender.targetObject()
        if sender is effect:
            return
        while sender is not None and not isinstance(sender, QWidget):
            sender = sender.parent()
        if sender is None or sender.isVisibleTo(self._widget):
            effect.invalidate()

    def eventFilter(self, watched, event):
        if sip.isdeleted(self._widget):
            return False
        effect = self._widget.graphicsEffect()
        if not isinstance(effect, _CachedOpacityEffect) or effect._building:
            return False
        kind = event.type()
        if effect._cache_revision and kind in (
                QEvent.Type.Resize, QEvent.Type.StyleChange, QEvent.Type.FontChange, QEvent.Type.PaletteChange,
                getattr(QEvent.Type, "DevicePixelRatioChange", None)):
            # Repolishing can finish over several posted events. Keep this
            # exceptional fade live; the next fade takes a fresh snapshot.
            effect._live = True
        if kind in self._EVENTS or kind == getattr(QEvent.Type, "DevicePixelRatioChange", None):
            effect.invalidate()
        elif (kind in (QEvent.Type.ChildAdded, QEvent.Type.ChildRemoved)
              and event.child() is not self._widget._fade_animation
              and (kind == QEvent.Type.ChildAdded or isinstance(event.child(), QWidget))):
            # New controls have not yet been observed. Fall back for this
            # transition and discover them before the next one.
            effect._live = True
            effect.invalidate()
        return False


class _CachedOpacityEffect(QGraphicsOpacityEffect):
    """Keep a QWidget source image for one short fade, without freezing its controls."""

    def __init__(self, widget):
        super().__init__(widget)
        self._pixmap = QPixmap()
        self._offset = QPoint()
        self._key = None
        self._building = False
        self._live = False
        self._cache_revision = 0

    def invalidate(self):
        if not self._building:
            self._pixmap = QPixmap()
            self._key = None
            self.update()

    def draw(self, painter):
        opacity = self.opacity()
        if self._live or self.opacityMask().style() != Qt.BrushStyle.NoBrush or opacity >= 1:
            super().draw(painter)
            return
        if opacity <= 0:
            return
        key = (self.sourceBoundingRect(Qt.CoordinateSystem.DeviceCoordinates),
               painter.worldTransform(), painter.device().devicePixelRatioF())
        if self._pixmap.isNull() or key != self._key:
            self._building = True
            try:
                pixmap, offset = self.sourcePixmap(Qt.CoordinateSystem.DeviceCoordinates, self.PixmapPadMode.NoPad)
            finally:
                self._building = False
            self._pixmap, self._offset, self._key = pixmap, offset, key
            self._cache_revision += 1
        painter.save()
        painter.setOpacity(opacity)
        painter.setWorldTransform(QTransform())
        painter.drawPixmap(self._offset, self._pixmap)
        painter.restore()


def _render_scene(scene, bounds, dpr):
    image = QImage(math.ceil(bounds.width() * dpr), math.ceil(bounds.height() * dpr),
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    scene.render(painter, QRectF(0, 0, bounds.width(), bounds.height()), bounds)
    painter.end()
    return image


def _shadow_pixmap(widget, blur, offset, color):
    """Use Qt's own blur, then remove its source without doubling rounded edges."""
    dpr = widget.devicePixelRatioF()
    source = QImage(math.ceil(widget.width() * dpr), math.ceil(widget.height() * dpr),
                    QImage.Format.Format_ARGB32_Premultiplied)
    source.setDevicePixelRatio(dpr)
    source.fill(Qt.GlobalColor.transparent)
    painter = QPainter(source)
    # DrawWindowBackground forces an opaque rectangle before QSS paints the
    # rounded frame. DrawChildren alone preserves the real alpha silhouette.
    widget.render(painter, QPoint(), QRegion(), QWidget.RenderFlag(0))
    # Only alpha matters to a shadow. An opaque center does not need its form
    # painted, but the edge includes the real rounded footer and its children.
    alpha_image = source.convertToFormat(QImage.Format.Format_Alpha8)
    data = alpha_image.constBits().asstring(alpha_image.sizeInBytes())
    inset = math.ceil(12 * dpr)
    width, height, stride = alpha_image.width(), alpha_image.height(), alpha_image.bytesPerLine()
    opaque_center = (width > 2 * inset and height > 2 * inset and
                     all(_NON_OPAQUE.search(data[y * stride + inset:y * stride + width - inset]) is None
                         for y in range(inset, height - inset)))
    region = (QRegion(widget.rect()).subtracted(QRegion(widget.rect().adjusted(12, 12, -12, -12)))
              if opaque_center else QRegion(widget.rect()))
    painter.save()
    painter.setClipRegion(region)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    painter.fillRect(widget.rect(), Qt.GlobalColor.transparent)
    painter.restore()
    widget.render(painter, QPoint(), region, QWidget.RenderFlag.DrawChildren)
    painter.end()

    scene = QGraphicsScene()
    item = scene.addPixmap(QPixmap.fromImage(source))
    effect = QGraphicsDropShadowEffect()
    effect.setBlurRadius(blur)
    effect.setOffset(offset)
    effect.setColor(color)
    item.setGraphicsEffect(effect)
    bounds = effect.boundingRectFor(item.boundingRect()).toAlignedRect()
    combined = _render_scene(scene, QRectF(bounds), dpr)
    effect.setEnabled(False)
    plain = _render_scene(scene, QRectF(bounds), dpr)

    plain_alpha = plain.convertToFormat(QImage.Format.Format_Alpha8)
    combined_alpha = combined.convertToFormat(QImage.Format.Format_Alpha8)
    original = plain_alpha.constBits().asstring(plain_alpha.sizeInBytes())
    alpha = bytearray(combined_alpha.constBits().asstring(combined_alpha.sizeInBytes()))
    # The composite alpha is A + shadow * (1-A). Opaque source runs are
    # removable in bulk; only its antialiased boundary needs scalar recovery.
    for match in _OPAQUE.finditer(original):
        alpha[match.start():match.end()] = b"\0" * (match.end() - match.start())
    for match in _PARTIAL.finditer(original):
        index = match.start()
        value = original[index]
        remainder = 255 - value
        alpha[index] = max(0, min(255, ((alpha[index] - value) * 255 + remainder // 2) // remainder))

    recovered = QImage(bytes(alpha), plain_alpha.width(), plain_alpha.height(), plain_alpha.bytesPerLine(),
                       QImage.Format.Format_Alpha8).copy()
    shadow = QImage(combined.size(), QImage.Format.Format_ARGB32_Premultiplied)
    shadow.fill(QColor(color.red(), color.green(), color.blue()))
    shadow.setAlphaChannel(recovered)
    shadow.setDevicePixelRatio(dpr)
    return QPixmap.fromImage(shadow), bounds


class _DialogRenderingMixin:
    """The original mask and fade animations, with a static shadow sibling.

    Scrolling and changing form values repaint the normal frame. They do not
    invalidate or blur the shadow. Shape/style/DPR changes rebuild it once.
    """

    def __init__(self, *args, **kwargs):
        # MaskDialogBase sets bare FramelessWindowHint in its constructor.
        # Preserve a native Dialog from that first call; promoting an already
        # laid-out child later leaves Windows with its old minimum-size hint.
        self._native_fade_enabled = _native_fade_supported()
        self._native_owner = None
        self._owner_geometry_timer = None
        self._shadow_options = None
        self._shadow_key = None
        self._shadow_pending = False
        self._shadow_timer = None
        self._shadow_building = False
        self._shadow_closing = False
        self._shadow_cache_revision = 0
        self._shadow_label = None
        self._shadow_bounds = None
        self._scroll_backgrounds = ()
        self._fade_animation = None
        self._fade_result = None
        self._source_watcher = None
        super().__init__(*args, **kwargs)
        self._shadow_label = QLabel(self)
        self._shadow_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._shadow_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._shadow_label.setStyleSheet("background: transparent; border: none;")
        self._shadow_label.hide()
        self._shadow_timer = QTimer(self)
        self._shadow_timer.setSingleShot(True)
        self._shadow_timer.timeout.connect(self._update_shadow)
        qconfig.themeChangedFinished.connect(self._invalidate_shadow)
        if self._native_fade_enabled:
            self._native_owner = self.parentWidget()
            self.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
            self.setMinimumSize(0, 0)
            self.setWindowOpacity(0)
            self._owner_geometry_timer = QTimer(self)
            self._owner_geometry_timer.setSingleShot(True)
            self._owner_geometry_timer.timeout.connect(self._sync_native_owner)
            if self._native_owner is not None:
                self._native_owner.installEventFilter(self)
                handle = self._native_owner.window().windowHandle()
                if handle is not None:
                    handle.screenChanged.connect(self._queue_owner_geometry)
                self._sync_native_owner()

    def setWindowFlags(self, flags):
        if self._native_fade_enabled:
            flags |= (Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint
                      | Qt.WindowType.NoDropShadowWindowHint)
        super().setWindowFlags(flags)

    def _queue_owner_geometry(self, *args):
        if sip.isdeleted(self):
            return
        if self._owner_geometry_timer is not None and not sip.isdeleted(self._owner_geometry_timer):
            self._owner_geometry_timer.start(0)

    def _sync_native_owner(self):
        if sip.isdeleted(self):
            return
        owner = self._native_owner
        if owner is None or sip.isdeleted(owner):
            return
        if not owner.isVisible():
            self._dismiss_with_owner()
            return
        if owner.isMinimized():
            return
        self.setFixedSize(owner.size())
        self.move(owner.mapToGlobal(QPoint()))
        if isinstance(getattr(self, "scroll", None), QWidget) and hasattr(self, "_fit_height"):
            self._fit_height()
        if self.widget.layout() is not None:
            self.widget.layout().activate()
        # Native WM_SIZE can paint before a later posted LayoutRequest. Do
        # not let the centered panel keep its previous, taller size hint for
        # that first frame after an owner shrink.
        self.layout().invalidate()
        self.layout().activate()

    def _dismiss_with_owner(self):
        if sip.isdeleted(self) or not self.isVisible():
            return
        if self._fade_animation is not None:
            self._fade_animation.stop()
            self._fade_animation.deleteLater()
            self._fade_animation = None
            self._fade_result = None
        # No exit animation can be seen after the owner disappears. Finish
        # the nested exec now, emitting the ordinary rejection only once.
        QDialog.done(self, QDialog.DialogCode.Rejected)

    def setScrollBackgrounds(self, *surfaces):
        """Fill scroll surfaces with the panel color to stop repainting lower dialogs."""
        self._scroll_backgrounds = tuple(
            (surface, surface.palette().brush(surface.backgroundRole()), surface.autoFillBackground())
            for surface in surfaces
        )
        self._sync_scroll_backgrounds()

    def _sync_scroll_backgrounds(self):
        if not self._scroll_backgrounds:
            return
        brush = self.widget.palette().brush(self.widget.backgroundRole())
        opaque = (self.graphicsEffect() is None and brush.style() == Qt.BrushStyle.SolidPattern
                  and brush.color().alpha() == 255)
        for surface, original_brush, original_fill in self._scroll_backgrounds:
            palette = surface.palette()
            palette.setBrush(surface.backgroundRole(), brush if opaque else original_brush)
            surface.setPalette(palette)
            # Only claim opacity by actually filling it. Non-solid or translucent
            # panel backgrounds retain the original transparent rendering.
            surface.setAutoFillBackground(opaque or original_fill)

    def setGraphicsEffect(self, effect):
        # Opacity effects render through a transparent intermediate image.
        # Keep the original transparent scroll surfaces during the existing
        # fades; restore the opaque backing only after Qt removes the effect.
        if effect is not None:
            for surface, _, original_fill in self._scroll_backgrounds:
                surface.setAutoFillBackground(original_fill)
        super().setGraphicsEffect(effect)
        self._sync_scroll_backgrounds()

    def setShadowEffect(self, blurRadius=60, offset=(0, 10), color=QColor(0, 0, 0, 100)):
        # Called twice by the upstream constructors; preserve the final values
        # without ever attaching a dynamic effect to the live panel.
        from PyQt6.QtCore import QPointF
        self._shadow_options = (float(blurRadius), QPointF(*offset), QColor(color))
        if hasattr(self, "widget"):
            self.widget.setGraphicsEffect(None)
        self._invalidate_shadow()

    def _invalidate_shadow(self, *args):
        self._shadow_key = None
        self._queue_shadow()

    def _queue_shadow(self):
        if (self._shadow_pending or self._shadow_building or self._shadow_closing or self._shadow_label is None
                or self._shadow_timer is None
                or not self.isVisible()):
            return
        self._shadow_pending = True
        self._shadow_timer.start(0)

    def _update_shadow(self):
        self._shadow_pending = False
        if self._shadow_timer is not None:
            self._shadow_timer.stop()
        if self._shadow_label is None or self._shadow_closing or not self.isVisible() or self._shadow_building:
            return
        self._sync_scroll_backgrounds()
        blur, offset, color = self._shadow_options
        dpr = self.widget.devicePixelRatioF()
        key = (self.widget.width(), self.widget.height(), dpr, blur, offset.x(), offset.y(), color.rgba(),
               self.styleSheet(), self.widget.styleSheet(), self.widget.palette().cacheKey())
        if key != self._shadow_key:
            self._shadow_building = True
            try:
                pixmap, self._shadow_bounds = _shadow_pixmap(self.widget, blur, offset, color)
                self._shadow_label.setPixmap(pixmap)
                self._shadow_key = key
                self._shadow_cache_revision += 1
            finally:
                self._shadow_building = False
        bounds = self._shadow_bounds
        self._shadow_label.setGeometry(self.widget.x() + bounds.x(), self.widget.y() + bounds.y(),
                                       bounds.width(), bounds.height())
        self._shadow_label.stackUnder(self.widget)
        self._shadow_label.show()
        effect = self.graphicsEffect()
        if isinstance(effect, _CachedOpacityEffect):
            effect.invalidate()

    def showEvent(self, event):
        if self._native_fade_enabled:
            self._sync_native_owner()
            if event.spontaneous() or not self.isVisible():
                QDialog.showEvent(self, event)
                return
        self._shadow_closing = False
        self.layout().activate()
        self._update_shadow()
        self._start_fade(True)
        QDialog.showEvent(self, event)

    def _start_fade(self, opening, result=None):
        previous = self.graphicsEffect()
        start = (self.windowOpacity() if self._native_fade_enabled else
                 previous.opacity() if isinstance(previous, _CachedOpacityEffect) else (0.0 if opening else 1.0))
        if self._fade_animation is not None:
            self._fade_animation.stop()
            self._fade_animation.setParent(None)
            self._fade_animation.deleteLater()
        # Create the driver before the effect's short-lived source watchers.
        animation = QPropertyAnimation(self)
        if self._native_fade_enabled:
            self.setGraphicsEffect(None)
            animation.setTargetObject(self)
            animation.setPropertyName(b"windowOpacity")
        else:
            if self._source_watcher is None:
                self._source_watcher = _FadeSourceWatcher(self)
            self._source_watcher.refresh(animation)
            effect = _CachedOpacityEffect(self)
            self.setGraphicsEffect(effect)
            animation.setTargetObject(effect)
            animation.setPropertyName(b"opacity")
        animation.setStartValue(start)
        animation.setEndValue(1.0 if opening else 0.0)
        animation.setDuration(200 if opening else 100)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic if opening else QEasingCurve.Type.Linear)
        self._fade_animation = animation
        self._fade_result = result
        animation.finished.connect(self._finish_fade)
        animation.start()

    def _finish_fade(self):
        animation, result = self._fade_animation, self._fade_result
        self._fade_animation = None
        self._fade_result = None
        self.setGraphicsEffect(None)
        if animation is not None:
            animation.deleteLater()
        if result is not None:
            self._onDone(result)

    def hideEvent(self, event):
        if self._native_fade_enabled and event.spontaneous():
            super().hideEvent(event)
            return
        if self._fade_animation is not None:
            self._fade_animation.stop()
            self._fade_animation.deleteLater()
            self._fade_animation = None
            self._fade_result = None
            self.setGraphicsEffect(None)
        if self._native_fade_enabled:
            self.setWindowOpacity(0)
        super().hideEvent(event)

    def done(self, code):
        # Match the original removal of the panel's dynamic shadow before its
        # 100ms fade-out; a queued resize must not bring that shadow back.
        self._shadow_closing = True
        if self._shadow_timer is not None:
            self._shadow_timer.stop()
        self._shadow_pending = False
        if self._shadow_label is not None:
            self._shadow_label.hide()
        self._start_fade(False, code)

    def keyPressEvent(self, event):
        if self._native_fade_enabled and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # The former child overlay had no implicit dialog default. Native
            # QDialog may automatically choose Cancel and discard an edit on
            # Return. Focused buttons handle their own keys before this point.
            event.ignore()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched, event):
        if sip.isdeleted(self):
            return False
        if self._native_fade_enabled and watched is self._native_owner:
            if event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
                self._sync_native_owner()
            elif event.type() in (QEvent.Type.WindowStateChange, QEvent.Type.Show, QEvent.Type.Close,
                                  getattr(QEvent.Type, "DevicePixelRatioChange", None)):
                self._queue_owner_geometry()
                self._invalidate_shadow()
            elif event.type() == QEvent.Type.Hide and not event.spontaneous():
                self._dismiss_with_owner()
        if watched is getattr(self, "widget", None):
            if event.type() in (QEvent.Type.Resize, QEvent.Type.StyleChange, QEvent.Type.PaletteChange):
                self._invalidate_shadow()
            elif event.type() == QEvent.Type.Move:
                self._queue_shadow()
        if event.type() == getattr(QEvent.Type, "DevicePixelRatioChange", None):
            self._invalidate_shadow()
        return super().eventFilter(watched, event)


class CachedShadowMessageBoxBase(_DialogRenderingMixin, MessageBoxBase):
    """Fluent form dialog with static shadows and an invalidated fade source."""


class CachedMessageBox(_DialogRenderingMixin, MessageBox):
    """The existing Fluent confirmation UI, sharing the same rendering path."""

    def __init__(self, title: str, content: str, parent=None):
        # Initialize empty labels before choosing PlainText, so profile names
        # cannot be interpreted as markup during the upstream setup either.
        self._initial_message = (title, content)
        super().__init__("", "", parent)

    def _adjustText(self):
        self.titleLabel.setTextFormat(Qt.TextFormat.PlainText)
        self.contentLabel.setTextFormat(Qt.TextFormat.PlainText)
        if self._initial_message is not None:
            title, self.content = self._initial_message
            self._initial_message = None
            self.titleLabel.setText(title)
        owner = self.parentWidget()
        width = max(self.titleLabel.width(), owner.window().width() if owner is not None else self.width())
        # Keep the original child-overlay wrapping after making the mask a
        # native window. Upstream otherwise raises this limit from 100 to 140.
        self.contentLabel.setText(TextWrap.wrap(self.content, max(min(width / 9, 100), 30), False)[0])
