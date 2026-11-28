# SPDX-License-Identifier: GPL-3.0-or-later
"""Interrupted page entrances retain their original travel and final selection."""

import os
from pathlib import Path
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6.QtCore import QAbstractAnimation, QCoreApplication, QEvent, QLocale, QObject, QPoint, QSettings, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget
from qfluentwidgets import FluentWindow

from app.preferences import AppPreferences
from UI.ui_main import MainUI


class MainNavigationMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        storage = QSettings(str(Path(self.temporary.name) / "preferences.ini"), QSettings.Format.IniFormat)
        storage.setValue("language", "en")
        storage.setValue("theme", "light")
        self.preferences = AppPreferences(ROOT / "resource", storage, QLocale("en"))
        self.window = MainUI(self.preferences)
        self.window.resize(1180, 800)
        self.window.show()
        self.app.processEvents()
        self.view = self.window.stackedWidget.view
        self.pages = [row[0] for row in self.window._navigation_labels]

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.temporary.cleanup()

    def click(self, index):
        item = self.window.navigationInterface.widget(self.pages[index].objectName())
        button = getattr(item, "itemWidget", item)
        QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())

    def sample(self, *times):
        animation = self.view._ani
        if animation.state() == QAbstractAnimation.State.Running:
            animation.pause()
        positions = []
        for moment in times:
            animation.setCurrentTime(moment)
            self.app.processEvents()
            page = self.view.currentWidget()
            positions.append(page.y())
            self.assertEqual(page.x(), 0)
            self.assertGreaterEqual(page.y(), 0)
            self.assertLessEqual(page.y(), 76)
            self.assertEqual(page.size(), self.view.contentsRect().size())
        return positions

    def finish(self, index):
        self.sample(300)
        indicator = self.window.navigationInterface.panel.indicator.scaleSlideAni.currentAni
        indicator.setCurrentTime(indicator.duration())
        self.app.processEvents()
        self.assertIs(self.view.currentWidget(), self.pages[index])
        self.assertEqual(self.pages[index].pos(), QPoint())
        selected = [page.objectName() for page in self.pages
                    if self.window.navigationInterface.widget(page.objectName()).isSelected]
        self.assertEqual(selected, [self.pages[index].objectName()])

    def test_three_interrupted_clicks_never_accumulate_page_offset(self):
        painted = []

        class Watch(QObject):
            def eventFilter(self, page, event):
                if event.type() == QEvent.Type.Paint:
                    painted.append((page.x(), page.y(), page.size()))
                return False

        watchers = []
        for page in self.pages:
            watcher = Watch(page)
            page.installEventFilter(watcher)
            watchers.append(watcher)
        for index in (1, 0, 1):
            self.click(index)
            positions = self.sample(0, 16, 32, 48, 64)
            self.assertEqual(positions[0], 76)
            self.assertTrue(all(b <= a for a, b in zip(positions, positions[1:])))
        self.finish(1)
        self.assertTrue(painted)
        self.assertTrue(all(x == 0 and 0 <= y <= 76 and size == self.view.contentsRect().size()
                            for x, y, size in painted))

    def test_every_page_route_keeps_original_entrance_and_final_selection(self):
        for source in range(len(self.pages)):
            for target in range(len(self.pages)):
                if source == target:
                    continue
                with self.subTest(source=source, target=target):
                    if self.view.currentWidget() is not self.pages[source]:
                        self.click(source)
                        self.finish(source)
                    self.click(target)
                    positions = self.sample(*range(0, 300, 16), 300)
                    self.assertEqual(positions[0], 76)
                    self.assertTrue(all(b <= a for a, b in zip(positions, positions[1:])))
                    self.finish(target)

    def test_repeated_current_page_clicks_keep_animation_position_and_time(self):
        self.click(1)
        self.sample(64)
        page, animation = self.pages[1], self.view._ani
        before = page.pos(), animation.currentTime(), animation.startValue()
        for _ in range(3):
            self.click(1)
            self.assertEqual((page.pos(), animation.currentTime(), animation.startValue()), before)
        self.finish(1)

    def test_unregistered_or_invalid_target_preserves_parent_behavior(self):
        unregistered = QWidget()
        unregistered.move(30, 90)
        self.addCleanup(unregistered.deleteLater)

        def result(call):
            try:
                call()
            except Exception as error:
                return type(error), str(error)
            return None

        for target in (None, unregistered, -1):
            with self.subTest(target=type(target).__name__):
                expected = result(lambda: FluentWindow.switchTo(self.window, target))
                self.assertIsNotNone(expected)
                self.assertEqual(result(lambda: self.window.switchTo(target)), expected)
                self.assertEqual(unregistered.pos(), QPoint(30, 90))
        self.assertIs(self.view.currentWidget(), self.pages[0])


if __name__ == "__main__":
    unittest.main()
