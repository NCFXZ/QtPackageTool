# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in Windows tests; the ordinary offscreen regression suite stays unchanged."""

import ctypes
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QRect, Qt, QTimer
from PyQt6.QtGui import QInputMethodEvent
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication, QDialog, QLayout, QWidget

from build.options import BuildOptions
from UI.ui_build_options import BuildOptionsDialog, QMAKE
from UI.ui_dialog_rendering import CachedMessageBox
from UI.ui_distribution_options import DistributionOptionsDialog
from UI.ui_project_tools import ProfilesDialog


class IgnoringOwner(QWidget):
    def closeEvent(self, event):
        event.ignore()


@unittest.skipUnless(sys.platform == "win32" and os.environ.get("QT_QPA_PLATFORM", "").split(":")[0] == "windows",
                     "requires an explicitly selected Windows QPA session")
class NativeDialogCompositorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.quit_on_close = cls.app.quitOnLastWindowClosed()
        cls.app.setQuitOnLastWindowClosed(False)

    @classmethod
    def tearDownClass(cls):
        cls.app.setQuitOnLastWindowClosed(cls.quit_on_close)

    def setUp(self):
        self.owners = []
        self.dialogs = []
        self.parent = self.owner()

    def owner(self, cls=QWidget):
        owner = cls()
        owner.resize(1180, 800)
        owner.move(60, 40)
        owner.show()
        self.owners.append(owner)
        self.app.processEvents()
        return owner

    def dialog(self, *, parent=None, distribution=False):
        cls = DistributionOptionsDialog if distribution else BuildOptionsDialog
        kwargs = {} if distribution else {"kind": QMAKE}
        dialog = cls(BuildOptions(output_format="inno"), parent=parent or self.parent, **kwargs)
        self.dialogs.append(dialog)
        return dialog

    def after(self, milliseconds, callback):
        timer = QTimer(self.parent)
        timer.setSingleShot(True)
        timer.timeout.connect(callback)
        timer.start(milliseconds)
        return timer

    def wait_until(self, predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(10)
        self.assertTrue(predicate())

    def tearDown(self):
        for dialog in self.dialogs:
            if not sip.isdeleted(dialog):
                dialog.hide()
                dialog.deleteLater()
        for owner in self.owners:
            if not sip.isdeleted(owner):
                owner.hide()
                owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_constructed_as_owned_window_and_tracks_exact_client_geometry(self):
        dialog = self.dialog(distribution=True)
        self.assertTrue(dialog._native_fade_enabled)
        self.assertTrue(dialog.isWindow())
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.windowType(), Qt.WindowType.Dialog)
        self.assertTrue(dialog.windowFlags() & Qt.WindowType.NoDropShadowWindowHint)
        self.assertEqual(dialog.layout().sizeConstraint(), QLayout.SizeConstraint.SetNoConstraint)
        dialog.show()
        self.wait_until(lambda: dialog._fade_animation is None)

        class PaintBounds(QObject):
            def __init__(self):
                super().__init__(dialog)
                self.frames = []
                dialog.widget.installEventFilter(self)

            def eventFilter(self, watched, event):
                if event.type() == QEvent.Type.Paint and not dialog._shadow_building:
                    self.frames.append((watched.geometry(), dialog.height()))
                return False

        paints = PaintBounds()
        for size in ((1500, 850), (1180, 680)):
            self.parent.resize(*size)
            self.parent.move(self.parent.pos() + QPoint(10, 10))
            self.app.processEvents()
            self.wait_until(lambda: dialog.widget.height() <= dialog.height() - 78)
            self.assertEqual(dialog.geometry(), QRect(self.parent.mapToGlobal(QPoint()), self.parent.size()))
            self.assertEqual(dialog.minimumSize(), self.parent.size())
            self.assertEqual(dialog.maximumSize(), self.parent.size())
            self.assertLessEqual(dialog.widget.height(), dialog.height() - 78)
            QTest.qWait(20)
        self.assertGreaterEqual(len(paints.frames), 2)
        self.assertTrue(all(rect.top() >= 39 and rect.bottom() < height - 38
                            for rect, height in paints.frames), paints.frames)
        from ctypes import wintypes
        get_window = ctypes.windll.user32.GetWindow
        get_window.argtypes = (wintypes.HWND, wintypes.UINT)
        get_window.restype = wintypes.HWND
        self.assertEqual(int(get_window(int(dialog.winId()), 4)), int(self.parent.winId()))

    def test_native_driver_and_rapid_cancel_do_not_create_a_qt_effect(self):
        dialog = self.dialog()
        dialog.show()
        animation = dialog._fade_animation
        animation.pause()
        animation.setCurrentTime(60)
        before = dialog.windowOpacity()
        self.assertIs(animation.targetObject(), dialog)
        self.assertEqual(animation.propertyName(), b"windowOpacity")
        self.assertIsNone(dialog.graphicsEffect())
        self.assertIsNone(dialog._source_watcher)
        finished = QSignalSpy(dialog.finished)
        dialog.reject()
        self.assertLessEqual(abs(dialog.windowOpacity() - before), 1 / 255)
        self.assertEqual(dialog._fade_animation.duration(), 100)
        self.wait_until(lambda: not dialog.isVisible())
        self.assertEqual(len(finished), 1)
        self.assertEqual(dialog.windowOpacity(), 0)

    def test_minimize_restore_keeps_modal_exec_running(self):
        dialog = self.dialog()
        finished = QSignalSpy(dialog.finished)
        checks = []
        self.after(40, self.parent.showMinimized)
        self.after(90, lambda: checks.append(dialog.isVisible() and len(finished) == 0))
        self.after(140, self.parent.showNormal)
        self.after(220, lambda: checks.append(self.app.activeModalWidget() is dialog))
        self.after(260, dialog.reject)
        self.after(2000, dialog.reject)
        self.assertEqual(dialog.exec(), QDialog.DialogCode.Rejected)
        self.assertEqual(checks, [True, True])
        self.assertEqual(len(finished), 1)

    def test_explicit_hide_while_minimized_finishes_modal_exec(self):
        dialog = self.dialog()
        finished = QSignalSpy(dialog.finished)
        self.after(30, self.parent.showMinimized)
        self.after(90, self.parent.hide)
        self.after(2000, dialog.reject)
        self.assertEqual(dialog.exec(), QDialog.DialogCode.Rejected)
        self.assertFalse(dialog.isVisible())
        self.assertIsNone(dialog._fade_animation)
        self.assertEqual(len(finished), 1)

    def test_owner_hide_and_accepted_close_finish_without_an_orphan(self):
        for action in ("hide", "close"):
            self.parent.showNormal()
            dialog = self.dialog()
            finished = QSignalSpy(dialog.finished)
            timer = self.after(50, getattr(self.parent, action))
            emergency = self.after(2000, dialog.reject)
            self.assertEqual(dialog.exec(), QDialog.DialogCode.Rejected)
            timer.stop()
            emergency.stop()
            self.assertFalse(dialog.isVisible())
            self.assertEqual(len(finished), 1)

    def test_ignored_owner_close_does_not_dismiss_the_dialog(self):
        owner = self.owner(IgnoringOwner)
        dialog = self.dialog(parent=owner)
        checks = []
        self.after(40, owner.close)
        self.after(100, lambda: checks.append(owner.isVisible() and dialog.isVisible()))
        self.after(150, dialog.reject)
        self.after(2000, dialog.reject)
        self.assertEqual(dialog.exec(), QDialog.DialogCode.Rejected)
        self.assertEqual(checks, [True])

    def test_hidden_owner_can_be_shown_before_the_first_dialog_show(self):
        self.parent.hide()
        dialog = self.dialog()
        self.assertFalse(dialog.isVisible())
        self.parent.show()
        dialog.show()
        self.wait_until(lambda: dialog._fade_animation is None)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.geometry(), QRect(self.parent.mapToGlobal(QPoint()), self.parent.size()))

    def test_close_and_escape_finish_once_and_restore_zero_for_reuse(self):
        for escape in (False, True):
            dialog = self.dialog()
            dialog.show()
            self.wait_until(lambda: dialog._fade_animation is None)
            finished = QSignalSpy(dialog.finished)
            if escape:
                QTest.keyClick(dialog, Qt.Key.Key_Escape)
            else:
                dialog.close()
            self.wait_until(lambda: not dialog.isVisible())
            self.assertEqual(len(finished), 1)
            dialog.show()
            self.assertLess(dialog.windowOpacity(), 0.02)
            dialog.hide()

    def test_profiles_confirmation_keeps_the_native_modal_owner_chain(self):
        with patch("UI.ui_project_tools.profiles.ProfileStore") as store:
            store.return_value.names.return_value = []
            outer = ProfilesDialog({"options": BuildOptions().to_dict()}, parent=self.parent)
        self.dialogs.append(outer)
        chain = []

        def inner():
            chain.append(self.app.activeModalWidget() is outer)
            box = CachedMessageBox("Delete Profile", "Existing confirmation content", outer)
            self.dialogs.append(box)
            self.after(30, lambda: chain.append(self.app.activeModalWidget() is box))
            self.after(60, box.reject)
            result = box.exec()
            chain.append(result == 0 and box.parentWidget() is outer and self.app.activeModalWidget() is outer)
            self.after(20, outer.reject)

        self.after(60, inner)
        self.after(2000, outer.reject)
        self.assertEqual(outer.exec(), QDialog.DialogCode.Rejected)
        self.assertEqual(chain, [True, True, True])

    def test_native_edit_focus_and_input_method_commit_remain_live(self):
        dialog = self.dialog()
        dialog.show()
        self.wait_until(lambda: dialog._fade_animation is None)
        edit = dialog._fields["qmake_arguments"]
        dialog.activateWindow()
        edit.setFocus()
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), edit)
        self.assertTrue(edit.testAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled))
        event = QInputMethodEvent()
        event.setCommitString("\u4e2d\u6587")
        self.app.sendEvent(edit, event)
        self.assertEqual(edit.text(), "\u4e2d\u6587")

    def test_return_in_an_edit_does_not_activate_implicit_cancel(self):
        dialog = self.dialog()
        dialog.show()
        self.wait_until(lambda: dialog._fade_animation is None)
        edit = dialog._fields["qmake_arguments"]
        edit.setText("CONFIG+=console")
        dialog.activateWindow()
        edit.setFocus()
        finished = QSignalSpy(dialog.finished)
        QTest.keyClick(edit, Qt.Key.Key_Return)
        QTest.qWait(140)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(len(finished), 0)
        self.assertEqual(edit.text(), "CONFIG+=console")
        dialog.yesButton.setFocus()
        QTest.keyClick(dialog.yesButton, Qt.Key.Key_Return)
        self.wait_until(lambda: not dialog.isVisible())
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(len(finished), 1)

    def test_deleting_owner_during_two_native_fades_cancels_all_owned_objects(self):
        outer = self.dialog()
        outer.show()
        upper = self.dialog(parent=outer, distribution=True)
        upper.show()
        self.parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.assertTrue(sip.isdeleted(outer))
        self.assertTrue(sip.isdeleted(upper))
