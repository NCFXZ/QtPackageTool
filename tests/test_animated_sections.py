# SPDX-License-Identifier: GPL-3.0-or-later
"""Conditional cards reveal smoothly while their fields keep their layout and values."""

import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6.QtCore import QAbstractAnimation, QCoreApplication, QEvent, QEasingCurve, QObject, QPoint, QSize
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import Theme, setTheme

from build.options import BuildOptions
from UI.ui_animated_section import AnimatedSection, SECTION_ANIMATION_DURATION
from UI.ui_build_options import BuildOptionsDialog, QMAKE, SUB_SETTING_INDENT
from UI.ui_distribution_options import DistributionOptionsDialog


class AnimatedSectionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.window.resize(1180, 680)
        self.window.show()

    def tearDown(self):
        self.window.hide()
        self.window.deleteLater()
        setTheme(Theme.LIGHT)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def section(self):
        card = QLabel("A conditional setting")
        card.setFixedHeight(100)
        section = AnimatedSection(card, indent=SUB_SETTING_INDENT, spacing=8)
        layout = QVBoxLayout(self.window)
        layout.addWidget(section)
        layout.addStretch()
        section.setExpanded(False, animate=False)
        self.app.processEvents()
        return section, card

    def dialog(self, options=None, *, distribution=False):
        cls = DistributionOptionsDialog if distribution else BuildOptionsDialog
        kwargs = {} if distribution else {"kind": QMAKE}
        dialog = cls(options or BuildOptions(), parent=self.window, **kwargs)
        dialog.show()
        QTest.qWait(240)
        return dialog

    def settle(self):
        QTest.qWait(SECTION_ANIMATION_DURATION + 40)

    def natural_card_height(self, card):
        layout = card.layout()
        needed = (layout.totalHeightForWidth(card.width()) if layout.hasHeightForWidth()
                  else layout.sizeHint().height())
        return max(card.minimumHeight(), needed)

    def prepare_font_layout(self, dialog, trigger, painted):
        """Complete the explicit font/text mutation before measuring animation.

        Fixed sleeps can capture an intermediate cached height. Invalidate the
        affected layout chain and require two actual, natural-height paints;
        animation-frame sampling below still uses only one event-loop pass.
        """
        slot = trigger.parentWidget()
        widgets = [*reversed(trigger.findChildren(QWidget)), trigger, slot, dialog.content, dialog.widget]
        for _ in range(10):
            for widget in widgets:
                widget.ensurePolished()
                if widget.layout() is not None:
                    widget.layout().invalidate()
                    widget.layout().activate()
                widget.updateGeometry()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            self.app.processEvents()
            dialog.scroll.ensureWidgetVisible(trigger)
            trigger.repaint()
            self.app.processEvents()
            if (trigger.height() == self.natural_card_height(trigger) and len(painted) >= 2
                    and painted[-1] == painted[-2]
                    and painted[-1][0] == painted[-1][1] == trigger.height()):
                return
        self.fail(f"Font layout did not reach a stable natural-height paint: {painted}")

    def test_initial_states_do_not_animate(self):
        dialog = self.dialog(BuildOptions(smoke_test=True))
        self.assertFalse(dialog.smoke_settings.animating)
        self.assertEqual(dialog.smoke_settings.height(), dialog.smoke_settings.content.height())
        self.assertIsNone(dialog.smoke_settings.graphicsEffect())
        self.assertIsNone(dialog.smoke_settings.content.graphicsEffect())
        dialog.hide()
        distribution = self.dialog(BuildOptions(no_translations=True), distribution=True)
        self.assertFalse(any(section.animating for section in distribution.content.findChildren(AnimatedSection)))
        self.assertFalse(distribution._fields["translation_languages"].isVisibleTo(distribution.content))
        self.assertFalse(distribution._fields["runtime_redist"].isVisibleTo(distribution.content))

    def test_reveal_uses_nonlinear_height_without_squashing_contents(self):
        section, card = self.section()
        section.setExpanded(True)
        section._animation.pause()
        section._animation.setCurrentTime(50)
        self.app.processEvents()
        self.assertEqual(section._animation.easingCurve().type(), QEasingCurve.Type.OutCubic)
        self.assertGreater(section.revealHeight, 50)  # OutCubic is already beyond its linear quarter.
        self.assertLess(section.revealHeight, 100)
        self.assertEqual(section.content.height(), 100)
        self.assertEqual(card.height(), 100)
        self.assertEqual(card.x(), SUB_SETTING_INDENT)
        section._animation.resume()
        self.settle()
        self.assertEqual(section.height(), 100)
        self.assertFalse(section.animating)

    def test_reversing_starts_from_the_current_height(self):
        section, card = self.section()
        section.setExpanded(True)
        section._animation.pause()
        section._animation.setCurrentTime(70)
        before = section.revealHeight
        section.setExpanded(False)
        self.assertEqual(section.revealHeight, before)
        self.assertEqual(section._animation.startValue(), before)
        section._animation.pause()
        section._animation.setCurrentTime(60)
        midway = section.revealHeight
        self.assertLess(midway, before)
        self.assertGreater(midway, 0)
        section.setExpanded(True)
        self.assertEqual(section._animation.startValue(), midway)
        self.settle()
        self.assertEqual(section.height(), 100)
        self.assertEqual(card.height(), 100)
        section.setExpanded(False)
        self.settle()
        self.assertTrue(section.isHidden())
        self.assertEqual(section.height(), 0)

    def test_hiding_owner_stops_animation_and_restores_final_state(self):
        section, _ = self.section()
        section.setExpanded(True)
        QTest.qWait(30)
        self.window.hide()
        self.assertFalse(section.animating)
        self.assertEqual(section._animation.state(), QAbstractAnimation.State.Stopped)
        self.window.show()
        self.app.processEvents()
        self.assertTrue(section.isVisible())
        self.assertEqual(section.height(), 100)

    def test_explicit_hide_during_reveal_does_not_show_the_section_again(self):
        section, _ = self.section()
        section.setExpanded(True)
        QTest.qWait(30)
        section.hide()
        self.assertFalse(section.animating)
        self.assertTrue(section.isHidden())
        section.show()
        self.assertEqual(section.height(), 100)

    def test_resize_and_theme_keep_natural_card_geometry(self):
        text = QLabel("A long conditional caption " * 10)
        text.setWordWrap(True)
        section = AnimatedSection(text, indent=SUB_SETTING_INDENT, spacing=8)
        section.setParent(self.window)
        section.resize(600, section.height())
        section.setExpanded(False, animate=False)
        section.setExpanded(True)
        section.resize(360, section.height())
        setTheme(Theme.DARK)
        self.settle()
        self.assertEqual(section.width(), 360)
        self.assertEqual(section.content.width(), 360)
        self.assertEqual(section.height(), section.content.height())
        self.assertEqual(section.height(), section._column.totalHeightForWidth(360))

    def test_smoke_reveal_preserves_fields_and_does_not_rebuild_stable_shadow(self):
        dialog = self.dialog()
        field = dialog._fields["smoke_arguments"]
        field.setText("--self-test --count 3")
        panel = dialog.widget.size()
        revision = dialog._shadow_cache_revision
        dialog._fields["smoke_test"].setChecked(True)
        QTest.qWait(60)
        self.assertTrue(dialog.smoke_settings.animating)
        self.assertEqual(dialog.widget.size(), panel)
        self.assertEqual(dialog._shadow_cache_revision, revision)
        self.settle()
        self.assertEqual(dialog._shadow_cache_revision, revision)
        self.assertEqual(field.text(), "--self-test --count 3")
        dialog._fields["smoke_test"].setChecked(False)
        self.settle()
        self.assertEqual(field.text(), "--self-test --count 3")
        self.assertTrue(dialog.smoke_settings.isHidden())

    def test_distribution_switches_animate_and_keep_user_values(self):
        dialog = self.dialog(distribution=True)
        field = dialog._fields["translation_languages"]
        section = field.parentWidget()
        while not isinstance(section, AnimatedSection):
            section = section.parentWidget()
        field.setText("zh_CN, en")
        dialog._fields["no_translations"].setChecked(True)
        self.assertTrue(section.animating)
        self.settle()
        self.assertTrue(section.isHidden())
        dialog._fields["no_translations"].setChecked(False)
        self.settle()
        self.assertEqual(field.text(), "zh_CN, en")
        policy, source = dialog._fields["runtime_policy"], dialog._fields["runtime_redist"]
        source.setText("C:/Runtime/VC_redist.x64.exe")
        policy.setCurrentIndex(policy.findData("redist"))
        self.settle()
        self.assertTrue(source.isVisibleTo(dialog.content))
        self.assertEqual(source.placeholderText(), "Required")
        policy.setCurrentIndex(policy.findData("app-local"))
        self.assertEqual(source.placeholderText(), "Detected automatically")
        self.assertEqual(source.text(), "C:/Runtime/VC_redist.x64.exe")
        policy.setCurrentIndex(policy.findData("external"))
        self.settle()
        self.assertFalse(source.isVisibleTo(dialog.content))
        self.assertEqual(source.text(), "C:/Runtime/VC_redist.x64.exe")

    def test_collapsing_includes_the_gap_without_a_final_sibling_jump(self):
        dialog = self.dialog(BuildOptions(smoke_test=True))
        section = dialog.smoke_settings
        following = dialog.distribution_caption.parentWidget().parentWidget()
        animation = section._animation
        # Check the same widget before/after its height reaches zero. Pausing
        # makes every sample independent of CI scheduling or rendering speed.
        section.setExpanded(False)
        animation.pause()
        samples = []
        for moment in (120, 140, 160, 180, SECTION_ANIMATION_DURATION):
            animation.setCurrentTime(moment)
            # ScrollArea and the section's slot each post a LayoutRequest.
            for _ in range(3):
                self.app.processEvents()
            samples.append((section.revealHeight, following.mapTo(dialog.content, QPoint()).y()))
        self.assertFalse(section.animating)
        self.assertTrue(section.isHidden())
        # Every pixel of sibling motion belongs to the revealed height,
        # including the final spacing. There is no extra 8px on hide.
        offsets = [position - height for height, position in samples]
        self.assertEqual(len(set(offsets)), 1, samples)

    def test_fit_height_ignores_stale_panel_size_hint(self):
        dialog = self.dialog(distribution=True)
        before = dialog.scroll.height()
        hint = dialog.widget.sizeHint()
        # Qt can keep the old parent hint while fixed scroll dimensions have
        # already changed. Subtracting one from the other creates negative
        # chrome and can make the viewport taller than the dialog panel.
        with patch.object(dialog.widget, "sizeHint", return_value=QSize(hint.width(), hint.height() - 300)):
            dialog._fit_height()
        self.assertEqual(dialog.scroll.height(), before)
        self.assertLessEqual(dialog.scroll.height(), dialog.widget.height())

    def test_resize_theme_reversal_restores_saturated_and_fitted_geometry(self):
        for distribution in (False, True):
            for height in (680, 980, 2600):
                with self.subTest(distribution=distribution, height=height):
                    setTheme(Theme.DARK)
                    self.window.resize(1645, height)
                    dialog = self.dialog(distribution=distribution)
                    self.assertLessEqual(dialog.widget.height(), height - 80)

                    def geometry():
                        return (dialog.widget.geometry(), dialog.scroll.viewport().size(),
                                dialog.content.size(), dialog.scroll.verticalScrollBar().maximum())

                    before = geometry()
                    switch = dialog._fields["no_translations" if distribution else "smoke_test"]
                    original = switch.isChecked()
                    switch.setChecked(not original)
                    QTest.qWait(50)
                    self.window.resize(1180, 680)
                    setTheme(Theme.LIGHT)
                    QTest.qWait(35)
                    switch.setChecked(original)
                    QTest.qWait(25)
                    self.window.resize(1645, height)
                    setTheme(Theme.DARK)
                    self.settle()
                    for _ in range(3):
                        self.app.processEvents()
                    self.assertEqual(geometry(), before)
                    self.assertLessEqual(dialog.widget.height(), height - 80)
                    self.assertLessEqual(dialog.scroll.height(), dialog.widget.height())
                    dialog.hide()
                    dialog.deleteLater()

    def test_conditional_cards_keep_natural_geometry_in_every_painted_frame(self):
        self.window.resize(1645, 980)
        for kind in ("smoke", "translations", "runtime"):
            for enlarged in (False, True):
                with self.subTest(kind=kind, enlarged=enlarged):
                    setTheme(Theme.LIGHT)
                    dialog = self.dialog(BuildOptions(smoke_test=True, runtime_policy="redist"),
                                         distribution=kind != "smoke")
                    field = dialog._fields[{
                        "smoke": "smoke_arguments", "translations": "translation_languages", "runtime": "runtime_redist",
                    }[kind]]
                    section = field.parentWidget()
                    while not isinstance(section, AnimatedSection):
                        section = section.parentWidget()
                    slot = section.parentWidget()
                    trigger = slot.layout().itemAt(0).widget()
                    if enlarged:
                        # A wrapped title and independently enlarged text must
                        # retain their natural height, rather than a fixed 70px.
                        title = trigger.layout().itemAt(0).widget().layout().itemAt(0).widget()
                        setup_paints = []
                        natural_height = self.natural_card_height

                        class FontPaintWatch(QObject):
                            def __init__(self, card, samples):
                                super().__init__(card)
                                self.samples = samples

                            def eventFilter(self, card, event):
                                if event.type() == QEvent.Type.Paint:
                                    self.samples.append((card.height(), natural_height(card), card.width()))
                                return False

                        font_watcher = FontPaintWatch(trigger, setup_paints)
                        trigger.installEventFilter(font_watcher)
                        title.setText("Long conditional setting with wrapped text 条件设置 " * 4)
                        enlarged_fonts = []
                        for label_index, label in enumerate(trigger.findChildren(QLabel)):
                            font = label.font()
                            if font.pixelSize() > 0:
                                size = round(font.pixelSize() * 1.3)
                                font.setPixelSize(size)
                                enlarged_fonts.append((label, "pixelSize", size))
                                unit = "px"
                            else:
                                size = font.pointSizeF() * 1.3
                                self.assertGreater(size, 0)
                                font.setPointSizeF(size)
                                enlarged_fonts.append((label, "pointSizeF", size))
                                unit = "pt"
                            label.setFont(font)
                            # Fluent labels declare their font in QSS too.
                            # Match the test font there so a later polish does
                            # not silently restore the original pixel size.
                            label.setObjectName(f"scaledFontLabel{label_index}")
                            label.setStyleSheet(label.styleSheet() +
                                                f"\n#scaledFontLabel{label_index} {{ font-size: {size}{unit}; }}")
                        self.prepare_font_layout(dialog, trigger, setup_paints)
                        for label, accessor, size in enlarged_fonts:
                            self.assertAlmostEqual(getattr(label.font(), accessor)(), size,
                                                   msg=(type(label).__name__, label.text(), label.styleSheet()))
                        self.assertEqual(trigger.height(), self.natural_card_height(trigger))
                        trigger.removeEventFilter(font_watcher)

                    index = next(i for i in range(dialog._column.count())
                                 if dialog._column.itemAt(i).widget() is slot)
                    following = next(dialog._column.itemAt(i).widget()
                                     for i in range(index + 1, dialog._column.count())
                                     if dialog._column.itemAt(i).widget() is not None)
                    children = [child for child in trigger.findChildren(QWidget) if child.isVisibleTo(trigger)]

                    def controls(children=children):
                        return tuple((child.geometry().x(), child.geometry().y(),
                                      child.width(), child.height()) for child in children)

                    expected_height, expected_controls = trigger.height(), controls()
                    offsets, painted = [], []

                    def snapshot(trigger=trigger, controls=controls, following=following, section=section,
                                 content=dialog.content):
                        return (trigger.height(), controls(),
                                following.mapTo(content, QPoint()).y() - section.revealHeight)

                    class FrameWatcher(QObject):
                        def __init__(self, parent, snapshot, samples):
                            super().__init__(parent)
                            self.snapshot, self.samples = snapshot, samples

                        def eventFilter(self, watched, event):
                            if event.type() == QEvent.Type.Paint:
                                self.samples.append(self.snapshot())
                            return False

                    watcher = FrameWatcher(trigger, snapshot, painted)
                    trigger.installEventFilter(watcher)
                    for expanded in (False, True, False):
                        section.setExpanded(expanded)
                        section._animation.pause()
                        for moment in (*range(0, SECTION_ANIMATION_DURATION, 16), SECTION_ANIMATION_DURATION):
                            section._animation.setCurrentTime(moment)
                            if expanded and not enlarged and moment == 64:
                                self.window.resize(1180, 680)
                                setTheme(Theme.DARK)
                            elif expanded and not enlarged and moment == 112:
                                self.window.resize(1645, 980)
                                setTheme(Theme.LIGHT)
                            # Exactly one event-loop pass: flushing repeatedly
                            # used to hide the stretched card's real paint.
                            self.app.processEvents()
                            height, placed, offset = snapshot()
                            self.assertEqual(height, expected_height, (kind, enlarged, moment))
                            self.assertEqual(placed, expected_controls, (kind, enlarged, moment))
                            offsets.append(offset)
                    # Reverse twice before reaching either end, retaining the
                    # same card/control geometry in the reversal's paint.
                    for expanded, moment in ((True, 64), (False, 32), (True, 80), (False, 200)):
                        section.setExpanded(expanded)
                        section._animation.pause()
                        section._animation.setCurrentTime(moment)
                        self.app.processEvents()
                        height, placed, offset = snapshot()
                        self.assertEqual(height, expected_height)
                        self.assertEqual(placed, expected_controls)
                        offsets.append(offset)
                    self.assertTrue(painted)
                    for height, placed, _ in painted:
                        self.assertEqual(height, expected_height)
                        self.assertEqual(placed, expected_controls)
                    self.assertEqual(len(set(offsets)), 1, (kind, enlarged, offsets))
                    trigger.removeEventFilter(watcher)
                    dialog.hide()
                    dialog.deleteLater()

    def test_painted_conditional_geometry_at_extra_device_scales(self):
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(ROOT / "tests") + os.pathsep + environment.get("PYTHONPATH", "")
        for scale in ("1.5", "2"):
            with self.subTest(scale=scale):
                environment["QT_SCALE_FACTOR"] = scale
                result = subprocess.run(
                    [sys.executable, "-B", "-m", "unittest", "test_animated_sections.AnimatedSectionsTests."
                     "test_conditional_cards_keep_natural_geometry_in_every_painted_frame"],
                    cwd=ROOT, env=environment, text=True, capture_output=True, timeout=45,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
