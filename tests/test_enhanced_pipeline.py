# SPDX-License-Identifier: GPL-3.0-or-later

"""User-visible contracts of the enhanced build, deploy and inspection flows."""

import json
import gc
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PyQt6.QtCore import QCoreApplication, QEvent, QLocale, QSettings
from PyQt6.QtWidgets import QApplication

from app.cli import expand_batch
from app.controller import QtPackage
from app.preferences import AppPreferences
from build.compiler import QtCompiler, Stage
import build.compiler as compiler_module
from build.options import BuildOptions
from toolchains.models import Toolchain


def write(path: Path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class RecordingProcess:
    running = False

    def __init__(self, hooks=None):
        self.started = []
        self.hooks = hooks or {}

    def start(self, program, arguments, cwd, env, **kwargs):
        name = Path(program).name
        self.started.append((name, list(arguments)))
        if name in self.hooks:
            self.hooks[name](Path(cwd), list(arguments))


class EnhancedPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.qt_bin = self.root / "Qt/6.5.3/mingw_64/bin"
        for name in ("qmake.exe", "windeployqt.exe", "Qt6Core.dll", "Qt6Cored.dll"):
            write(self.qt_bin / name)
        write(self.qt_bin.parent / "mkspecs/qconfig.pri", "QT_VERSION = 6.5.3\nQT_ARCH = x86_64\nQT_CONFIG = shared\nQT_GCC_MAJOR_VERSION = 11\nQT_GCC_MINOR_VERSION = 2\n")
        self.compiler_bin = self.root / "Qt/Tools/mingw1120_64/bin"
        for name in ("gcc.exe", "g++.exe", "mingw32-make.exe"):
            write(self.compiler_bin / name)
        self.compiler = Toolchain(self.compiler_bin, "x86_64", "11.2")
        self.output = self.root / "output"
        self.output.mkdir()
        for target, value in (
            ("validate_startup_libraries", None),
            ("resolve_third_party", []),
            ("check_special_modules", []),
        ):
            mocked = patch.object(compiler_module, target, return_value=value)
            mocked.start()
            self.addCleanup(mocked.stop)
        pe = patch("deployment.pe.read_pe_imports", return_value=(0x8664, ["Qt6Core.dll"]))
        pe.start()
        self.addCleanup(pe.stop)

    @staticmethod
    def dispose_window(window):
        # Close is intentionally non-destructive in normal application use.
        # Tests must release the complete widget tree before later theme tests
        # iterate QFluentWidgets' weak style registry.
        window._shutdown_compiler()
        ui = window.ui
        ui.close()
        ui.deleteLater()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        window.ui = None
        del ui
        gc.collect()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def builder(self, hooks=None):
        compiler = QtCompiler()
        compiler.process = RecordingProcess(hooks)
        result = {"targets": None, "inspected": False}
        compiler.finished_signal.connect(lambda path: result.update(path=path))
        compiler.error_signal.connect(lambda message: result.update(error=message))
        compiler.targets_signal.connect(lambda targets: result.update(targets=targets))
        compiler.inspection_finished_signal.connect(lambda: result.update(inspected=True))
        self.addCleanup(compiler.deleteLater)
        return compiler, result

    def run_build(self, project, options, hooks=None, *, compiler=True, failed_stage=None):
        builder, result = self.builder(hooks)
        builder.compile_qt_project(str(project), str(self.qt_bin), self.compiler if compiler else None,
                                   str(self.output), [], True, True, 2, options)
        for _ in range(30):
            if builder._stage is None:
                break
            builder.process_finished(1 if builder._stage == failed_stage else 0)
        self.assertIsNone(builder._stage, "Build did not reach a terminal state")
        return builder, result

    def qmake_hooks(self):
        def qmake(cwd, arguments):
            write(cwd / "Makefile", "DESTDIR_TARGET = release/app.exe\n")
            write(cwd / ".qt-settings-", "release\n")
        return {"qmake.exe": qmake, "mingw32-make.exe": lambda cwd, arguments: write(cwd / "release/app.exe", "executable")}

    def cmake_hooks(self):
        write(self.root / "Qt/Tools/CMake_64/bin/cmake.exe")
        write(self.root / "Qt/Tools/Ninja/ninja.exe")
        def cmake(cwd, arguments):
            build = cwd / ".qt-cmake"
            if "-S" in arguments:
                reply = build / ".cmake/api/v1/reply"
                targets = {
                    "demo.json": {"name": "demo", "type": "EXECUTABLE", "artifacts": [{"path": "demo.exe"}]},
                    "helper.json": {"name": "helper", "type": "EXECUTABLE", "artifacts": [{"path": "tools/helper.exe"}]},
                }
                write(reply / "index-1.json", json.dumps({"objects": [{"kind": "codemodel", "jsonFile": "codemodel.json"}]}))
                write(reply / "codemodel.json", json.dumps({"configurations": [{"name": "Release", "projects": [{"name": "demo"}], "targets": [{"jsonFile": name} for name in targets]}]}))
                for name, target in targets.items():
                    write(reply / name, json.dumps(target))
            elif "--build" in arguments:
                write(build / "demo.exe", "main")
                write(build / "tools/helper.exe", "helper")
        return {"cmake.exe": cmake}

    def test_existing_exe_deploys_without_compiler_and_zip_matches_report(self):
        project = write(self.root / "programs/app.exe", "existing-executable")
        builder, result = self.run_build(project, BuildOptions(mode="deploy", output_format="zip", package_name="Example"), compiler=False)
        self.assertNotIn("error", result)
        self.assertEqual([name for name, _ in builder.process.started], ["windeployqt.exe"])
        self.assertEqual((result["path"] / "app.exe").read_text(), "existing-executable")
        report = json.loads((result["path"] / "QtPackageTool-report.json").read_text(encoding="utf-8"))
        self.assertIsNone(report["metadata"]["compiler"])
        self.assertEqual(report["status"], "success")
        self.assertIn("app.exe", {entry["path"] for entry in report["files"]})
        with zipfile.ZipFile(self.output / "Example.zip") as archive:
            self.assertEqual(archive.testzip(), None)
            self.assertEqual(archive.read("app.exe"), b"existing-executable")
            self.assertIn("QtPackageTool-report.html", archive.namelist())

    def test_existing_companion_executables_are_deployed_together(self):
        project = write(self.root / "programs/app.exe", "main")
        write(project.parent / "helper.exe", "helper")
        builder, result = self.run_build(project, BuildOptions(mode="deploy", targets=("helper.exe",)), compiler=False)
        self.assertNotIn("error", result)
        self.assertTrue((result["path"] / "helper.exe").is_file())
        deploy_arguments = builder.process.started[0][1]
        self.assertEqual(sum(argument.endswith(".exe") for argument in deploy_arguments), 2)

    def test_cmake_explicit_multi_target_selection_preserves_both_programs(self):
        project = write(self.root / "demo/CMakeLists.txt")
        builder, result = self.run_build(project, BuildOptions(targets=("demo", "helper")), self.cmake_hooks())
        self.assertNotIn("error", result)
        self.assertEqual({path.name for path in result["path"].glob("*.exe")}, {"demo.exe", "helper.exe"})
        build_arguments = next(arguments for name, arguments in builder.process.started if "--build" in arguments)
        self.assertIn("helper", build_arguments)
        self.assertTrue((result["path"] / "QtPackageTool-report.json").is_file())

    def test_target_inspection_configures_only_and_publishes_no_package(self):
        project = write(self.root / "demo/CMakeLists.txt")
        (self.qt_bin / "windeployqt.exe").unlink()
        builder, result = self.run_build(project, BuildOptions(list_targets=True), self.cmake_hooks())
        self.assertNotIn("error", result)
        self.assertTrue(result["inspected"])
        self.assertEqual(set(result["targets"]), {"demo", "helper"})
        self.assertEqual(len(builder.process.started), 1)
        self.assertNotIn("path", result)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_failed_build_keeps_diagnostic_report_and_can_be_discarded(self):
        project = write(self.root / "app/app.pro")
        _, result = self.run_build(project, BuildOptions(), self.qmake_hooks(), failed_stage=Stage.BUILD)
        self.assertIn("error", result)
        retained = list(self.output.glob(".qt-build-*"))
        self.assertEqual(len(retained), 1)
        report_path = retained[0] / ".qt-diagnostics/QtPackageTool-report.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "failed")
        self.assertIn("exit code 1", report["metadata"]["error"])
        _, discarded = self.run_build(project, BuildOptions(keep_failed=False), self.qmake_hooks(), failed_stage=Stage.BUILD)
        self.assertIn("error", discarded)
        self.assertEqual(list(self.output.glob(".qt-build-*")), retained)

    def test_successful_build_report_has_command_provenance(self):
        project = write(self.root / "app/app.pro")
        _, result = self.run_build(project, BuildOptions(), self.qmake_hooks())
        self.assertNotIn("error", result)
        report = json.loads((result["path"] / "QtPackageTool-report.json").read_text(encoding="utf-8"))
        commands = report["metadata"]["commands"]
        self.assertEqual([Path(command["program"]).name for command in commands], ["qmake.exe", "mingw32-make.exe", "windeployqt.exe"])
        self.assertTrue(all(len(file["sha256"]) == 64 for file in report["files"]))

    def test_enhanced_qmake_preserves_custom_destdir_and_previous_package(self):
        project = write(self.root / "app/app.pro")
        old_file = write(self.output / "custom/user.txt", "keep previous package")
        hooks = self.qmake_hooks()
        original = hooks["qmake.exe"]
        def configure(cwd, arguments):
            original(cwd, arguments)
            write(cwd / ".qt-destdir-", "../custom\n")
        hooks["qmake.exe"] = configure
        _, result = self.run_build(project, BuildOptions(), hooks)
        self.assertNotIn("error", result)
        self.assertEqual(result["path"], self.output / "custom-2")
        self.assertEqual(old_file.read_text(encoding="utf-8"), "keep previous package")
        self.assertTrue((result["path"] / "app.exe").is_file())

    def test_batch_matrix_expands_configuration_and_qt_without_mutating_defaults(self):
        document = {"defaults": {"project": "app/app.pro", "output": "out", "options": {"smoke_test": True}},
                    "jobs": [{"matrix": {"qt": ["Qt5", "Qt6"], "configuration": ["Release", "Debug"]}}]}
        jobs = expand_batch(document, self.root)
        self.assertEqual(len(jobs), 4)
        self.assertEqual({job["options"]["configuration"] for job in jobs}, {"Release", "Debug"})
        self.assertTrue(all(job["options"]["smoke_test"] for job in jobs))
        self.assertNotIn("configuration", document["defaults"]["options"])

    def test_gui_restores_advanced_options_and_deploys_without_a_compiler_pair(self):
        project = write(self.root / "programs/app.exe")
        preferences = AppPreferences(ROOT / "resource", QSettings(str(self.root / "prefs.ini"), QSettings.Format.IniFormat), QLocale("en"))
        options = BuildOptions(mode="deploy", configuration="RelWithDebInfo", targets=("helper.exe",),
                               output_format="zip", dependency_paths=(str(self.root / "libs"),), smoke_test=True)
        preferences.save_project_session({"project": str(project), "output": str(self.output), "kit": str(self.qt_bin), "options": options.to_dict()})
        with patch.object(QtPackage, "scan_qt_path"):
            window = QtPackage(preferences)
        self.addCleanup(self.dispose_window, window)
        window.refresh_qt_kits({"Qt 6.5.3": Toolchain(self.qt_bin, "x86_64", "11.2", "6.5.3")}, [])
        pair = window.ui.qt_package_settings.kit_combo.currentData()
        self.assertIsNotNone(pair)
        self.assertIsNone(pair[1])
        restored = window._build_options()
        self.assertEqual(restored.configuration, "RelWithDebInfo")
        self.assertEqual(restored.targets, ("helper.exe",))
        self.assertTrue(restored.smoke_test)
        self.assertEqual(restored.output_format, "zip")
        window.save_session()
        self.assertEqual(preferences.project_session()["options"], restored.to_dict())

    def test_switching_projects_drops_incompatible_previous_project_targets(self):
        first = write(self.root / "first/first.pro")
        second = write(self.root / "second/second.pro")
        preferences = AppPreferences(ROOT / "resource", QSettings(str(self.root / "prefs.ini"), QSettings.Format.IniFormat), QLocale("en"))
        with patch.object(QtPackage, "scan_qt_path"):
            window = QtPackage(preferences)
        self.addCleanup(self.dispose_window, window)
        window.set_project_file(str(first))
        window._options = BuildOptions(targets=("old-target",), preset="old-preset", toolchain_file="old-toolchain.cmake")
        window.set_project_file(str(second))
        self.assertEqual(window._build_options().targets, ())
        self.assertEqual(window._build_options().preset, "")
        self.assertEqual(window._build_options().toolchain_file, "")

    def test_environment_check_reports_in_the_log_and_ignores_stale_results(self):
        project = write(self.root / "programs/app.exe")
        preferences = AppPreferences(ROOT / "resource", QSettings(str(self.root / "prefs.ini"), QSettings.Format.IniFormat), QLocale("en"))
        with patch.object(QtPackage, "scan_qt_path"):
            window = QtPackage(preferences)
        self.addCleanup(self.dispose_window, window)
        window.set_project_file(str(project))
        window.set_output_directory(str(self.output))
        window.refresh_qt_kits({"Qt 6.5.3": Toolchain(self.qt_bin, "x86_64", "11.2", "6.5.3")}, [])
        page = window.ui.qt_package_project
        notices = []
        window.emit_operation_status.connect(lambda *notice: notices.append(notice))
        payload = {"kit": str(self.qt_bin), "request_id": window._preflight_id - 1,
                   "project": str(project), "output": str(self.output), "options": window._build_options().to_dict()}
        window._checking = True
        page.check_button.setDisabled(True)
        window._preflight_finished(payload)
        self.assertNotIn("Setup check:", page.package_terminal.toPlainText())
        self.assertEqual(notices, [])
        self.assertTrue(page.check_button.isEnabled())

        report = {"ok": True, "capabilities": {"version": "6.5.3", "platform": "windows", "arch": "x86_64",
                                               "compiler_kind": "mingw", "linkage": "shared"},
                  "issues": [{"severity": "warning", "code": "ninja", "message": "Ninja not found", "path": ""}]}
        payload.update(request_id=window._preflight_id, report=report,
                       probe={"qmake": {"returncode": 0, "output": "QMake version 3.1\nUsing Qt 6.5.3\n"},
                              "windeployqt": {"error": "not runnable"}})
        # QFileDialog returns forward slashes on Windows, while worker Path
        # snapshots use native separators. Equivalent paths are not a change.
        window.qt_project_file_path = project.as_posix()
        window.qt_project_output_path = self.output.as_posix()
        window._preflight_finished(payload)
        log = page.package_terminal.toPlainText()
        self.assertIn("Qt 6.5.3: windows / x86_64 / mingw / shared", log)
        self.assertIn("[Warning] Ninja not found", log)
        self.assertIn("qmake: QMake version 3.1", log)
        self.assertIn("windeployqt: not runnable", log)
        self.assertIn("Setup check: 0 error(s), 1 warning(s)", log)
        self.assertEqual(notices[-1][0], -1)
        window.ui.qt_package_settings.package_name_edit.setText("invalid\nname")
        self.assertFalse(window.save_session())
        window._preflight_finished(payload)
        self.assertIn("setup changed", page.package_terminal.toPlainText())

    def test_reading_targets_reports_to_the_advanced_options_dialog(self):
        project = write(self.root / "app/CMakeLists.txt", "project(App)\n")
        preferences = AppPreferences(ROOT / "resource", QSettings(str(self.root / "prefs.ini"), QSettings.Format.IniFormat), QLocale("en"))
        with patch.object(QtPackage, "scan_qt_path"):
            window = QtPackage(preferences)
        self.addCleanup(self.dispose_window, window)
        window.set_project_file(str(project))
        window.refresh_qt_kits({"Qt 6.5.3": Toolchain(self.qt_bin, "x86_64", "11.2", "6.5.3")}, [self.compiler])
        dialog = Mock()
        window._options_dialog = dialog
        with patch.object(window, "_start_build") as start:
            window._read_targets(BuildOptions())
        start.assert_not_called()
        dialog.set_targets_status.assert_called_once_with("No output directory selected.", error=True)

        window.set_output_directory(str(self.output))
        with patch.object(window, "_start_build") as start:
            window._read_targets(BuildOptions(preset="ci"))
        options = start.call_args.args[0]
        self.assertTrue(options.list_targets and options.preset == "ci")
        dialog.set_targets_loading.assert_called_with(True)
        window.is_compiling = True
        window._targets_ready({"app": "app.exe", "tool": "tool.exe"})
        dialog.set_available_targets.assert_called_once_with(["app", "tool"])
        window._inspection_finished()
        dialog.set_targets_loading.assert_called_with(False)
        self.assertFalse(window._inspecting or window.is_compiling)
        # Reading targets never marks the packaging page as running or finished.
        self.assertIsNone(window.ui._packaging_badge_level)

    def test_executable_selects_deploy_mode_and_kits_without_a_compiler(self):
        program = write(self.root / "programs/app.exe")
        project = write(self.root / "app/app.pro")
        preferences = AppPreferences(ROOT / "resource", QSettings(str(self.root / "prefs.ini"), QSettings.Format.IniFormat), QLocale("en"))
        with patch.object(QtPackage, "scan_qt_path"):
            window = QtPackage(preferences)
        self.addCleanup(self.dispose_window, window)
        settings = window.ui.qt_package_settings
        window.refresh_qt_kits({"Qt 6.5.3": Toolchain(self.qt_bin, "x86_64", "11.2", "6.5.3")}, [])
        self.assertEqual(settings.kit_combo.count(), 0)
        window.set_project_file(str(program))
        self.assertEqual(window._build_options().mode, "deploy")
        self.assertEqual(settings.kit_combo.count(), 1)
        self.assertIn("deployed without building", settings.project_caption.text())
        self.assertEqual(window.ui.qt_package_project._summary_labels["mode"].text(), "Deploy Existing EXE · Release")
        window.set_project_file(str(project))
        self.assertEqual(window._build_options().mode, "build")
        self.assertEqual(settings.kit_combo.count(), 0)


if __name__ == "__main__":
    unittest.main()
