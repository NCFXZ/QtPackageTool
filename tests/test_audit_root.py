# SPDX-License-Identifier: GPL-3.0-or-later
import os
import sys
import tempfile
import unittest
import gc
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from PyQt6.QtCore import QLocale, QSettings, QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication, QWidget
from app.preferences import AppPreferences, DEFAULT_IDLE_WARNING
from build.arguments import join_arguments, split_arguments
from build.compiler import QtCompiler, Stage, BUILD_STOPPED_MESSAGE
from build.options import BuildOptions
from UI.ui_build_options import BuildOptionsDialog
from UI.ui_distribution_options import DistributionOptionsDialog
from UI.ui_package_project import QtPackageProjectUI
from app.task_logs import TaskLog
from UI.ui_project_tools import ProfilesDialog
from app.profiles import ProfileStore


class AuditBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gc.collect()
        self.app.processEvents()

    def test_windows_argument_round_trip_and_invalid_quotes(self):
        args = ["", "simple", "C:\\folder with space\\", 'NAME="quoted value"', 'x\\\\"y', "--value=a=b"]
        self.assertEqual(split_arguments(join_arguments(args)), args)
        with self.assertRaisesRegex(ValueError, "unclosed"):
            split_arguments('--value="unfinished')
        self.assertEqual(BuildOptions(smoke_arguments=("",)).smoke_arguments, ("",))

    def test_fractional_smoke_duration_survives_dialog_save(self):
        window = QWidget()
        window.resize(1180, 800)
        dialog = BuildOptionsDialog(BuildOptions(smoke_timeout=0.25), parent=window)
        self.assertTrue(dialog.validate())
        self.assertEqual(dialog.result_options.smoke_timeout, 0.25)
        dialog.deleteLater()
        window.deleteLater()
        self.app.processEvents()

    def test_corrupt_idle_preference_recovers(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.Format.IniFormat)
            settings.setValue("build/idleWarning", "9" * 5000)
            preferences = AppPreferences(ROOT / "resource", settings, QLocale("en_US"))
            self.assertEqual(preferences.idle_warning, DEFAULT_IDLE_WARNING)

    def test_verification_merges_modules_but_drops_tool_output(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.Format.IniFormat)
            preferences = AppPreferences(ROOT / "resource", settings, QLocale("en_US"))
            for module in ("Core", "Widgets", "Quick"):
                preferences.save_verification({"key": "same-kit", "modules": {module: {"compiled": True, "started": True, "stages": "large output"}}})
            record = preferences.verification_records()["same-kit"]
            self.assertEqual(set(record["modules"]), {"Core", "Widgets", "Quick"})
            self.assertNotIn("stages", record["modules"]["Core"])

    def test_automatic_session_does_not_persist_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.Format.IniFormat)
            preferences = AppPreferences(ROOT / "resource", settings, QLocale("en_US"))
            preferences.save_project_session({"options": BuildOptions(cmake_arguments=("-DPASSWORD=private session value",)).to_dict()})
            self.assertNotIn("private session value", settings.value("project/session", ""))
            self.assertIn("[redacted]", str(preferences.project_session()))

    def test_profile_dialog_saves_and_loads_current_options(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ProfileStore(Path(folder) / "profiles.json")
            session = {"project": str(Path(folder) / "app.pro"), "output": folder,
                       "options": BuildOptions(stage_timeout=30.5, package_name="Example").to_dict()}
            window = QWidget()
            with patch("app.profiles.ProfileStore", return_value=store):
                dialog = ProfilesDialog(session, window)
            dialog.names.setText("Saved Example")
            dialog._save()
            loaded = []
            dialog.session_loaded.connect(loaded.append)
            self.assertTrue(dialog.validate())
            self.assertEqual(loaded[0]["options"]["stage_timeout"], 30.5)
            self.assertEqual(loaded[0]["options"]["package_name"], "Example")
            dialog.deleteLater()
            window.deleteLater()

    def test_python_stage_timeout_is_checked_during_copy_or_hash(self):
        compiler = QtCompiler()
        compiler.options = BuildOptions(stage_timeout=0.1)
        compiler._stage = compiler._deadline_stage = Stage.RESOURCE_COPY
        compiler._deadline_since = 0
        with self.assertRaises(TimeoutError):
            compiler._check_cancelled()

    def test_distribution_options_round_trip(self):
        options = BuildOptions(stage_timeout=45.5, total_timeout=1000, installer_app_id="0f701fe0-0a00-4a14-894d-0d52c3042b72",
                               publisher="Example", translation_languages=("zh_CN", "en"),
                               exclude_patterns=("*.exp", "docs/*.tmp"), archive_symbols=True)
        window = QWidget()
        dialog = DistributionOptionsDialog(options, parent=window, kind="deploy")
        self.assertTrue(dialog.validate())
        self.assertEqual(dialog.result_options, options)
        dialog.deleteLater()
        window.deleteLater()

    def test_full_task_log_export_survives_screen_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            task = TaskLog(Path(folder))
            page = QtPackageProjectUI()
            page.task_log_path = task.path
            for number in range(2050):
                line = f"build-line-{number:04d}\n"
                task.write(line)
                page.append_terminal(line)
            task.write("--access-token=synthetic-private-value\n")
            task.close()
            self.assertNotIn("build-line-0000", page.package_terminal.toPlainText())
            target = Path(folder) / "export.log"
            with patch("UI.ui_package_project.QFileDialog.getSaveFileName", return_value=(str(target), "")):
                page.save_log()
            exported = target.read_text(encoding="utf-8")
            self.assertIn("build-line-0000", exported)
            self.assertIn("build-line-2049", exported)
            self.assertNotIn("synthetic-private-value", exported)
            page.deleteLater()

    def test_secret_split_across_pipe_chunks_never_reaches_log(self):
        with tempfile.TemporaryDirectory() as folder:
            task = TaskLog(Path(folder))
            task.write("--access-")
            task.write("token=split-private")
            task.write("-value\nnormal output\n")
            task.close()
            self.assertNotIn("split-private", task.path.read_text(encoding="utf-8"))
            self.assertIn("normal output", task.path.read_text(encoding="utf-8"))

    def test_stage_timeout_cannot_publish_success(self):
        compiler = QtCompiler()
        compiler._stage = Stage.BUILD
        compiler._timeout_error = "configured time limit exceeded"
        errors, successes = [], []
        compiler.error_signal.connect(errors.append)
        compiler.finished_signal.connect(successes.append)
        compiler.process_finished(0)
        self.assertEqual(errors, ["configured time limit exceeded"])
        self.assertEqual(successes, [])

    def test_failed_report_does_not_delete_retained_files(self):
        for reason in ("link failed", BUILD_STOPPED_MESSAGE):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as folder:
                compiler = QtCompiler()
                compiler._stage = Stage.BUILD
                compiler._enhanced = True
                compiler.options = BuildOptions(keep_failed=True)
                compiler._build_root = Path(folder) / "build"
                compiler._build_root.mkdir()
                marker = compiler._build_root / "Makefile"
                marker.write_text("failure evidence", encoding="utf-8")
                with patch("build.compiler.write_report", side_effect=OSError("disk full")):
                    compiler._finish(error=reason)
                self.assertTrue(marker.exists())


if __name__ == "__main__":
    unittest.main()
