# SPDX-License-Identifier: GPL-3.0-or-later

"""Advanced option editing, project-kind sections, lists, target reading, translations and high-DPI layout."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6 import sip
from PyQt6.QtCore import QPoint, QRect, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QApplication, QDialog, QLabel, QLineEdit, QListWidget, QWidget,
)
from unittest.mock import patch
from qfluentwidgets import DropDownPushButton, SimpleCardWidget, StrongBodyLabel, SwitchButton, Theme, setTheme

from app.localization import load_translators
from build.cmake import configure_presets
from build.options import BuildOptions
import UI.ui_layout_settings as ls
from UI.ui_build_options import (
    CMAKE, DEPLOY, DIALOG_MARGIN, QMAKE, SUB_SETTING_INDENT, BuildOptionsDialog, SecondsSpinBox, distribution_summary,
    join_arguments, options_summary, split_arguments,
)
from UI.ui_distribution_options import DistributionOptionsDialog

WINDOW_SIZES = ((1180, 680), (1180, 800))


def close_dialog(app, dialog) -> None:
    if not sip.isdeleted(dialog) and dialog.isVisible():
        dialog.reject()
    # The Fluent dialog fades out before it reports its result.
    for _ in range(40):
        if sip.isdeleted(dialog) or not dialog.isVisible():
            break
        QTest.qWait(10)
    app.processEvents()


PLACED_CONTROLS = (QLabel, QAbstractButton, QLineEdit, QAbstractSpinBox, QListWidget, SwitchButton)


def ancestors(widget, stop):
    owner = widget.parentWidget()
    while owner is not None and owner is not stop:
        yield owner
        owner = owner.parentWidget()


def assert_tidy_cards(dialog, context) -> None:
    """Cards line up on both edges, keep their controls inside, and sit close together with no stretched gaps."""
    content = dialog.content
    column = content.layout()
    right = content.width() - column.contentsMargins().right()
    assert dialog.scroll.horizontalScrollBar().maximum() == 0, context
    assert content.width() <= dialog.scroll.viewport().width(), context
    opaque = dialog.graphicsEffect() is None
    assert content.autoFillBackground() == opaque, context
    if opaque:
        assert content.palette().brush(content.backgroundRole()) == dialog.widget.palette().brush(dialog.widget.backgroundRole()), context
    shown = [card for card in content.findChildren(SimpleCardWidget) if card.isVisibleTo(content)]
    assert shown, context
    for card in shown:
        origin = card.mapTo(content, QPoint(0, 0))
        nested = card.parentWidget() in dialog._nested_groups
        assert origin.x() == (SUB_SETTING_INDENT if nested else 0), (context, origin.x())
        assert origin.x() + card.width() == right, (context, origin.x(), card.width(), right)
        # Only the controls the dialog places itself; lists and spin boxes own internal scroll bars and editors.
        visible = [child for child in card.findChildren(PLACED_CONTROLS) if child.isVisibleTo(card)
                   and not any(isinstance(owner, (QListWidget, QAbstractSpinBox)) for owner in ancestors(child, card))]
        for child in visible:
            rect = QRect(child.mapTo(card, QPoint(0, 0)), child.size())
            assert card.rect().contains(rect), (context, type(child).__name__, rect, card.rect())
    widgets = [column.itemAt(index).widget() for index in range(column.count())]
    widgets = [widget for widget in widgets if widget is not None and widget.isVisibleTo(content)]
    largest = 2 * column.spacing() + ls.SECTION_SPACING
    for upper, lower in zip(widgets, widgets[1:]):
        gap = lower.y() - upper.geometry().bottom() - 1
        assert 0 <= gap <= largest, (context, gap)


def assert_cards_inside(dialog, context) -> None:
    """Dialogs without a scroll area keep every card, and the controls placed in it, inside the dialog."""
    frame = dialog.widget.rect()
    for card in dialog.widget.findChildren(SimpleCardWidget):
        if not card.isVisibleTo(dialog.widget):
            continue
        assert frame.contains(QRect(card.mapTo(dialog.widget, QPoint(0, 0)), card.size())), (context, card.geometry())
        for child in card.findChildren(PLACED_CONTROLS):
            if child.isVisibleTo(card) and not any(isinstance(owner, (QListWidget, QAbstractSpinBox)) for owner in ancestors(child, card)):
                rect = QRect(child.mapTo(card, QPoint(0, 0)), child.size())
                assert card.rect().contains(rect), (context, type(child).__name__, rect, card.rect())


def nested_dialogs(window):
    """The dialogs opened from the advanced options, in the states that show the most settings."""
    from UI.ui_project_tools import ProfilesDialog, SuggestedFoldersDialog, ToolchainDialog
    with patch("app.profiles.ProfileStore") as store:
        store.return_value.names.return_value = []
        profiles = ProfilesDialog({}, window)
    return (DistributionOptionsDialog(BuildOptions(output_format="inno", runtime_policy="redist"), parent=window),
            profiles, ToolchainDialog([], None, window), SuggestedFoldersDialog(["C:/third party/bin"], window))


def layout_worker(scale: str, output: Path):
    from PyQt6.QtGui import QFontDatabase
    app = QApplication([])
    for name in ("segoeui.ttf", "msyh.ttc"):
        font = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Fonts" / name
        if font.is_file():
            QFontDatabase.addApplicationFont(str(font))
    output.mkdir(parents=True, exist_ok=True)
    result = {"requested_scale": scale, "actual_scale": app.primaryScreen().devicePixelRatio(), "layouts": [], "screenshots": [], "dialogs": []}
    assert abs(result["actual_scale"] - float(scale)) < .01, result
    for language in ("en", "zh_CN"):
        translators = load_translators(language, ROOT / "resource")
        for translator in translators:
            app.installTranslator(translator)
        try:
            for theme in (Theme.LIGHT, Theme.DARK):
                setTheme(theme)
                for size in WINDOW_SIZES:
                    window = QWidget()
                    window.resize(*size)
                    window.show()
                    dialog = BuildOptionsDialog(BuildOptions(targets=("viewer",), dependency_paths=("C:/third party/bin",)),
                                                ("viewer", "helper", "worker"), window)
                    dialog.show()
                    QTest.qWait(50)
                    sections = [label.text() for label in dialog.content.findChildren(StrongBodyLabel)]
                    if language == "zh_CN":
                        assert dialog.windowTitle() != "Advanced Options"
                        assert not set(sections) & {"Build", "Deployment"}, sections
                    else:
                        assert sections == ["Build", "Deployment"], sections
                    for smoke in (False, True):
                        dialog._fields["smoke_test"].setChecked(smoke)
                        QTest.qWait(250)
                        frame = dialog.widget.geometry()
                        # The dialog stays inside the smallest window with a margin on every side.
                        assert frame.top() >= DIALOG_MARGIN // 2 and frame.bottom() <= size[1] - DIALOG_MARGIN // 2, (language, size, frame)
                        assert dialog.smoke_settings.isVisibleTo(dialog.content) == smoke
                        context = (scale, language, theme.value, size, smoke)
                        assert_tidy_cards(dialog, context)
                        scroll = dialog.scroll
                        result["layouts"].append({"language": language, "theme": theme.value, "size": size, "smoke": smoke,
                                                  "content_height": scroll.height(),
                                                  "vertical_maximum": scroll.verticalScrollBar().maximum()})
                        if size == WINDOW_SIZES[-1]:
                            path = output / f"{language}-{theme.value.lower()}-smoke-{'on' if smoke else 'off'}.png"
                            assert dialog.widget.grab().save(str(path))
                            result["screenshots"].append(str(path))
                    close_dialog(app, dialog)
                    if size == WINDOW_SIZES[-1]:
                        for nested in nested_dialogs(window):
                            nested.show()
                            QTest.qWait(50)
                            name = type(nested).__name__
                            context = (scale, language, theme.value, name)
                            if isinstance(nested, DistributionOptionsDialog):
                                assert_tidy_cards(nested, context)
                            else:
                                assert_cards_inside(nested, context)
                            path = output / f"{language}-{theme.value.lower()}-{name}.png"
                            assert nested.widget.grab().save(str(path))
                            result["dialogs"].append(str(path))
                            close_dialog(app, nested)
                    window.close()
                    window.deleteLater()
                    app.processEvents()
        finally:
            for translator in reversed(translators):
                app.removeTranslator(translator)
    setTheme(Theme.LIGHT)
    (output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


class ArgumentTextTests(unittest.TestCase):
    def test_command_line_round_trip_keeps_spaces_quotes_and_backslashes(self):
        arguments = ["-DUSE_SQL=ON", "-DCUSTOM_PATH=C:\\path with spaces", 'DEFINES+=NAME="x"', "CONFIG+=console"]
        text = join_arguments(arguments)
        self.assertEqual(text, subprocess.list2cmdline(arguments))
        self.assertEqual(split_arguments(text), arguments)
        self.assertEqual(split_arguments('  --a   "b c"\t--d=C:\\x\\  '), ["--a", "b c", "--d=C:\\x\\"])
        self.assertEqual(split_arguments('"" ""'), ["", ""])

    def test_configure_presets_follow_includes_and_skip_hidden_ones(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "cmake").mkdir()
            (root / "cmake" / "shared.json").write_text(json.dumps(
                {"version": 4, "configurePresets": [{"name": "base", "hidden": True}, {"name": "ci"}]}), encoding="utf-8")
            (root / "CMakePresets.json").write_text(json.dumps(
                {"version": 4, "include": ["cmake/shared.json"], "configurePresets": [{"name": "release"}]}), encoding="utf-8")
            (root / "CMakeUserPresets.json").write_text(json.dumps(
                {"version": 4, "include": ["CMakePresets.json"], "configurePresets": [{"name": "mine"}, {"name": "ci"}]}),
                encoding="utf-8")
            self.assertEqual(configure_presets(root), ["ci", "release", "mine"])
            (root / "CMakeUserPresets.json").write_text("{broken", encoding="utf-8")
            self.assertEqual(configure_presets(root), ["ci", "release"])
        self.assertEqual(configure_presets(Path(folder)), [])


class BuildOptionsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show_dialog(self, options=None, targets=(), kind="", presets=(), height=800):
        window = QWidget()
        window.resize(1180, height)
        window.show()
        dialog = BuildOptionsDialog(options or BuildOptions(), targets, window, kind=kind, presets=presets)
        dialog.show()
        QTest.qWait(30)
        self.addCleanup(window.close)
        self.addCleanup(close_dialog, self.app, dialog)
        return dialog

    def save(self, dialog):
        dialog.yesButton.click()
        for _ in range(40):
            if dialog.result() == QDialog.DialogCode.Accepted:
                break
            QTest.qWait(10)
        return dialog.result()

    def test_editing_and_saving_preserves_unexposed_project_settings(self):
        original = BuildOptions(mode="deploy", backend="windows", configuration="RelWithDebInfo", keep_failed=False,
                                output_format="zip", idle_warning_seconds=300)
        dialog = self.show_dialog(original)
        fields = dialog._fields
        fields["preset"].setText("release-vcpkg")
        fields["toolchain_file"].setText("C:/third party/toolchain.cmake")
        fields["cmake_arguments"].setText('-DUSE_SQL=ON "-DCUSTOM_PATH=C:/path with spaces"')
        fields["qmake_arguments"].setText("CONFIG+=console")
        fields["install"].setChecked(True)
        dialog.dll_folders.addItem("C:/third party/bin")
        fields["smoke_test"].setChecked(True)
        fields["smoke_arguments"].setText("--self-test --offline")
        fields["smoke_timeout"].setValue(5)
        self.assertEqual(self.save(dialog), QDialog.DialogCode.Accepted)
        value = dialog.result_options
        # Settings chosen on the project page or in Settings pass through unchanged.
        self.assertEqual((value.mode, value.backend, value.configuration), ("deploy", "windows", "RelWithDebInfo"))
        self.assertEqual((value.keep_failed, value.output_format, value.idle_warning_seconds), (False, "zip", 300))
        self.assertEqual(value.preset, "release-vcpkg")
        self.assertEqual(value.cmake_arguments, ("-DUSE_SQL=ON", "-DCUSTOM_PATH=C:/path with spaces"))
        self.assertEqual(value.qmake_arguments, ("CONFIG+=console",))
        self.assertEqual(value.smoke_arguments, ("--self-test", "--offline"))
        self.assertEqual(value.dependency_paths, ("C:/third party/bin",))
        self.assertEqual(value.smoke_timeout, 5)
        self.assertTrue(value.install and value.smoke_test)

    def test_saved_arguments_are_shown_as_one_command_line(self):
        dialog = self.show_dialog(BuildOptions(cmake_arguments=("-DA=1", "-DPATH=C:/with space")), kind=CMAKE)
        self.assertEqual(dialog._fields["cmake_arguments"].text(), '-DA=1 "-DPATH=C:/with space"')

    def test_project_kind_shows_only_the_settings_that_apply(self):
        cmake = self.show_dialog(kind=CMAKE, presets=("debug", "release"))
        self.assertIn("preset", cmake._fields)
        self.assertNotIn("qmake_arguments", cmake._fields)
        preset = cmake._fields["preset"]
        self.assertEqual([preset.itemText(index) for index in range(preset.count())], ["debug", "release"])
        qmake = self.show_dialog(kind=QMAKE)
        self.assertIn("qmake_arguments", qmake._fields)
        self.assertFalse({"preset", "toolchain_file", "cmake_arguments", "install"} & set(qmake._fields))
        original = BuildOptions(preset="kept", targets=("viewer",), cmake_arguments=("-DX=1",))
        deploy = self.show_dialog(original, kind=DEPLOY)
        self.assertIsNone(deploy.available_targets)
        self.assertFalse({"preset", "qmake_arguments", "cmake_arguments"} & set(deploy._fields))
        self.assertEqual(self.save(deploy), QDialog.DialogCode.Accepted)
        # Hidden build settings are kept for when the project is built again.
        self.assertEqual(deploy.result_options, original)

    def test_dialog_fits_its_content_without_empty_space(self):
        dialog = self.show_dialog(kind=QMAKE, height=1100)
        content = dialog.content
        last = [w for w in (content.layout().itemAt(i).widget() for i in range(content.layout().count()))
                if w is not None and w.isVisibleTo(content)][-1]
        self.assertEqual(dialog.scroll.verticalScrollBar().maximum(), 0)
        self.assertLessEqual(content.height() - last.geometry().bottom(), 2)
        assert_tidy_cards(dialog, "qmake")

    def test_smoke_test_settings_appear_only_when_it_is_on(self):
        dialog = self.show_dialog()
        self.assertTrue(dialog.smoke_settings.isHidden())
        before = dialog.scroll.height()
        dialog._fields["smoke_test"].setChecked(True)
        QTest.qWait(250)
        self.assertFalse(dialog.smoke_settings.isHidden())
        self.assertGreaterEqual(dialog.scroll.height(), before)
        assert_tidy_cards(dialog, "smoke")

    def test_dll_folders_are_added_and_removed_from_a_list(self):
        dialog = self.show_dialog(BuildOptions(dependency_paths=("C:/a", "C:/b")))
        folders = dialog.dll_folders
        self.assertEqual([folders.item(row).text() for row in range(folders.count())], ["C:/a", "C:/b"])
        self.assertFalse(dialog.remove_dll_folder_button.isEnabled())
        folders.item(0).setSelected(True)
        self.assertTrue(dialog.remove_dll_folder_button.isEnabled())
        dialog.remove_dll_folder_button.click()
        self.assertEqual(self.save(dialog), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.result_options.dependency_paths, ("C:/b",))

    def test_targets_are_chosen_from_a_list(self):
        dialog = self.show_dialog(BuildOptions(targets=("viewer", "manual")), kind=CMAKE)
        self.assertEqual(dialog.selected_targets(), ["viewer", "manual"])
        requested = []
        dialog.targets_requested.connect(requested.append)
        dialog.read_targets_button.click()
        self.assertEqual(requested[0].targets, ("viewer", "manual"))
        dialog.set_targets_loading(True)
        self.assertFalse(dialog.yesButton.isEnabled() or dialog.read_targets_button.isEnabled())
        dialog.set_available_targets(["viewer", "helper", "worker"])
        dialog.set_targets_loading(False)
        self.assertTrue(dialog.yesButton.isEnabled())
        # Reading replaces the list; a target the project no longer has is dropped.
        self.assertEqual(dialog.selected_targets(), ["viewer"])
        dialog.available_targets.item(0).setCheckState(Qt.CheckState.Unchecked)
        dialog.available_targets.item(2).setCheckState(Qt.CheckState.Checked)
        self.assertEqual(self.save(dialog), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.result_options.targets, ("worker",))

    def test_invalid_values_keep_the_dialog_open(self):
        dialog = self.show_dialog()
        dialog._fields["preset"].setText("bad\0preset")
        dialog.yesButton.click()
        QTest.qWait(150)
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.error_label.isVisible())

    def test_cancel_keeps_the_original_options(self):
        original = BuildOptions(preset="unchanged", targets=("viewer",))
        dialog = self.show_dialog(original)
        dialog._fields["preset"].setText("discard me")
        close_dialog(self.app, dialog)
        self.assertEqual(dialog.result_options, original)

    def test_summary_names_only_settings_that_apply(self):
        options = BuildOptions(preset="ci", qmake_arguments=("CONFIG+=x",), targets=("a", "b"), smoke_test=True)
        self.assertEqual(options_summary(options, CMAKE), "Preset: ci · Targets: 2 · Smoke test")
        self.assertEqual(options_summary(options, QMAKE), "Extra arguments: 1 · Targets: 2 · Smoke test")
        self.assertEqual(options_summary(options, DEPLOY), "Smoke test")
        self.assertEqual(options_summary(options, CMAKE, limit=1), "Preset: ci · 2 more")
        self.assertEqual(options_summary(BuildOptions()), "Using default settings")

    def show_distribution(self, options=None):
        window = QWidget()
        window.resize(1180, 800)
        window.show()
        dialog = DistributionOptionsDialog(options or BuildOptions(), parent=window)
        dialog.show()
        QTest.qWait(30)
        self.addCleanup(window.close)
        self.addCleanup(close_dialog, self.app, dialog)
        return dialog

    def test_summary_names_distribution_settings_and_installer_ones_only_for_installers(self):
        options = BuildOptions(runtime_policy="app-local", exclude_patterns=("*.exp",), publisher="Example", stage_timeout=30)
        self.assertEqual(options_summary(options, DEPLOY), "Exclusions: 1 · App-local runtime · Time limits")
        self.assertEqual(options_summary(options, DEPLOY, output_format="inno"),
                         "Exclusions: 1 · App-local runtime · Installer settings · Time limits")
        self.assertEqual(distribution_summary(BuildOptions(sign_thumbprint="ABC", no_opengl_sw=True)),
                         ["Graphics components", "Code signing"])

    def test_distribution_changes_wait_for_the_advanced_save(self):
        dialog = self.show_dialog(BuildOptions(preset="kept"), kind=CMAKE)
        self.assertEqual(dialog.distribution_caption.text(), "Using default settings")
        dialog._fields["preset"].setText("edited")

        def accept(nested):
            nested._fields["archive_symbols"].setChecked(True)
            return nested.validate()

        with patch.object(DistributionOptionsDialog, "exec", accept):
            dialog._edit_distribution()
        self.assertEqual(dialog.distribution_caption.text(), "Symbol archive")
        self.assertEqual(dialog.result_options, BuildOptions(preset="kept"))
        self.assertEqual(self.save(dialog), QDialog.DialogCode.Accepted)
        self.assertTrue(dialog.result_options.archive_symbols)
        self.assertEqual(dialog.result_options.preset, "edited")

    def test_distribution_sections_show_only_settings_that_apply(self):
        dialog = self.show_distribution()
        sections = [label.text() for label in dialog.content.findChildren(StrongBodyLabel)]
        self.assertEqual(sections, ["Package Contents", "Runtime", "Code Signing", "Time Limits"])
        self.assertNotIn("installer_app_id", dialog._fields)
        self.assertEqual(dialog.yesButton.text(), "OK")
        self.assertEqual(dialog._fields["stage_timeout"].text(), "No limit")
        languages = dialog._fields["translation_languages"]
        self.assertTrue(languages.isVisibleTo(dialog.content))
        dialog._fields["no_translations"].setChecked(True)
        QTest.qWait(250)
        self.assertFalse(languages.isVisibleTo(dialog.content))
        source, policy = dialog._fields["runtime_redist"], dialog._fields["runtime_policy"]
        self.assertFalse(source.isVisibleTo(dialog.content))
        policy.setCurrentIndex(policy.findData("redist"))
        QTest.qWait(250)
        self.assertTrue(source.isVisibleTo(dialog.content))
        self.assertEqual(source.placeholderText(), "Required")
        policy.setCurrentIndex(policy.findData("app-local"))
        self.assertEqual(source.placeholderText(), "Detected automatically")
        assert_tidy_cards(dialog, "distribution")
        installer = self.show_distribution(BuildOptions(output_format="inno", publisher="Example"))
        self.assertIn("Installer", [label.text() for label in installer.content.findChildren(StrongBodyLabel)])
        self.assertTrue(installer.validate())
        self.assertEqual(installer.result_options.publisher, "Example")

    def test_seconds_drop_trailing_zeros(self):
        box = SecondsSpinBox(0.1, 3600, 10)
        self.assertNotIn(box.locale().decimalPoint(), box.textFromValue(10))
        self.assertEqual(box.valueFromText(box.textFromValue(0.25)), 0.25)

    def test_more_options_menu_skips_the_compiler_for_existing_programs(self):
        for kind, enabled in ((CMAKE, True), (DEPLOY, False)):
            dialog = self.show_dialog(kind=kind)
            actions = dialog.findChild(DropDownPushButton).menu().menuActions()
            self.assertEqual([action.text() for action in actions], ["Project Profiles...", "Toolchain..."])
            self.assertEqual(actions[1].isEnabled(), enabled)
            # The project tools sit level with the cards, not over the scroll bar gap.
            button = dialog.findChild(DropDownPushButton)
            right = button.mapTo(dialog.widget, QPoint(button.width(), 0)).x()
            card = dialog.content.findChildren(SimpleCardWidget)[0]
            self.assertEqual(right, card.mapTo(dialog.widget, QPoint(card.width(), 0)).x())
        self.assertIsNone(self.show_distribution().findChild(DropDownPushButton))

    def test_suggested_folders_need_a_project_and_skip_listed_ones(self):
        self.assertFalse(self.show_dialog().suggest_dll_action.isEnabled())
        dialog = self.show_dialog(BuildOptions(dependency_paths=("C:/b",)), kind=CMAKE)
        self.assertTrue(dialog.suggest_dll_action.isEnabled())
        requested = []
        dialog.suggestions_requested.connect(lambda: requested.append(True))
        dialog.suggest_dll_action.trigger()
        self.assertEqual(requested, [True])
        dialog.add_dependency_folders(["C:/b", "C:/c", ""])
        self.assertEqual(dialog.dependency_folders(), ["C:/b", "C:/c"])

    def test_translated_cards_fit_at_three_device_scales(self):
        for scale in ("1", "1.5", "2"):
            with self.subTest(scale=scale):
                output = ROOT / "logs" / "build-options-ui" / ("scale-" + scale)
                completed = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--layout-worker", scale, str(output)],
                    env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": scale}, capture_output=True, text=True, timeout=90)
                self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                result = json.loads((output / "result.json").read_text(encoding="utf-8"))
                self.assertEqual(len(result["layouts"]), 16)
                self.assertEqual(len(result["screenshots"]), 8)
                self.assertEqual(len(result["dialogs"]), 16)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--layout-worker":
        layout_worker(sys.argv[2], Path(sys.argv[3]))
    else:
        unittest.main()
