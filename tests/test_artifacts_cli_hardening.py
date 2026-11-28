# SPDX-License-Identifier: GPL-3.0-or-later

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from argparse import Namespace
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from app import cli
from deployment.artifacts import create_artifact
from deployment.artifacts import installer_script, prepare_package, artifact_from_folder
from deployment.tools import run_tool
from deployment.signing import sign_file
from deployment.runtimes import prepare_runtime
from build.options import BuildOptions


class ArtifactCliHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.package = self.root / "package"
        self.package.mkdir()

    def test_zip_clamps_old_and_future_dates_without_changing_contents(self):
        for name, stamp in (("old.txt", 0), ("future.txt", 7511356800)):
            path = self.package / name
            path.write_bytes(name.encode())
            os.utime(path, (stamp, stamp))
        archive = create_artifact(self.package)
        with zipfile.ZipFile(archive) as stream:
            self.assertEqual(stream.getinfo("old.txt").date_time[0], 1980)
            self.assertEqual(stream.getinfo("future.txt").date_time[0], 2107)
            for name in ("old.txt", "future.txt"):
                self.assertEqual(stream.read(name), name.encode())
            self.assertIsNone(stream.testzip())

    def batch_args(self):
        source = self.root / "jobs.json"
        source.write_text(json.dumps({"jobs": [{"project": "app.pro", "qt": "qt", "output": "out"}]}), encoding="utf-8")
        return Namespace(file=source, report=self.root / "report.json", fail_fast=False)

    def test_existing_batch_report_prevents_all_work_and_keeps_previous_bytes(self):
        args = self.batch_args()
        args.report.write_bytes(b"previous run")
        with patch.object(cli, "run_job") as run, self.assertRaises(FileExistsError):
            cli._run_batch(args, Event())
        run.assert_not_called()
        self.assertEqual(args.report.read_bytes(), b"previous run")

    def test_batch_checkpoints_completed_jobs_before_starting_next_job(self):
        args = self.batch_args()
        document = json.loads(args.file.read_text())
        document["jobs"] *= 2
        args.file.write_text(json.dumps(document), encoding="utf-8")
        count = []
        def run(*_, **__):
            checkpoint = json.loads(args.report.read_text(encoding="utf-8"))
            self.assertEqual(len(checkpoint["results"]), len(count))
            count.append(True)
            return {"ok": True}
        with patch.object(cli, "run_job", side_effect=run), contextlib.redirect_stderr(io.StringIO()):
            value = cli._run_batch(args, Event())
        self.assertTrue(value["ok"], value)
        self.assertEqual(json.loads(args.report.read_text(encoding="utf-8")), value)

    def test_mid_batch_report_failure_returns_completed_results(self):
        args = self.batch_args()
        writer = cli._write_batch_report
        def write(path, value, *, reserve=False):
            if not reserve:
                raise OSError("disk full")
            writer(path, value, reserve=True)
        with patch.object(cli, "_write_batch_report", side_effect=write), patch.object(cli, "run_job", return_value={"ok": True}), contextlib.redirect_stderr(io.StringIO()):
            value = cli._run_batch(args, Event())
        self.assertFalse(value["ok"])
        self.assertEqual(len(value["results"]), 1)
        self.assertEqual(value["report_error"], "disk full")

    def test_generic_tool_timeout_is_not_qt_startup_success(self):
        result = run_tool(Path(sys.executable), arguments=("-c", "import time;time.sleep(10)"), timeout=0.1)
        self.assertEqual(result["status"], "timed_out")
        self.assertIn("0.1 seconds", result["error"])
        self.assertLess(result["duration"], 2)

    def test_generic_tool_does_not_apply_qt_diagnostic_rules_or_environment(self):
        result = run_tool(Path(sys.executable), arguments=("-c", "import os;print('module foo is not installed');print(os.environ.get('QT_DEBUG_PLUGINS','unset'))"), timeout=3)
        self.assertEqual(result["status"], "exited")
        self.assertIn("module foo is not installed", result["output"])
        self.assertIn("unset", result["output"])

    def test_output_callback_failure_stays_inside_owned_tool_runner(self):
        def fail(*_):
            raise OSError("log is full")
        result = run_tool(Path(sys.executable), arguments=("-c", "print('ready',flush=True);import time;time.sleep(5)"), timeout=1,
                          output_callback=fail)
        self.assertEqual(result["status"], "failed")
        self.assertIn("log is full", result["error"])

    def test_installer_metadata_has_stable_identity_languages_and_shortcuts(self):
        (self.package / "Example.exe").write_bytes(b"project")
        license_file = self.root / "LICENSE.txt"
        license_file.write_text("license", encoding="utf-8")
        options = BuildOptions(installer_app_id="7da963e5-e6c7-4f86-a603-3868933b2c90", publisher="Example Publisher",
                               license_file=str(license_file), installer_languages=("english", "german"), desktop_shortcut=True)
        first = installer_script(self.package, self.root, "FirstName", "1.0", options=options)
        second = installer_script(self.package, self.root, "SecondName", "1.1", options=options)
        self.assertEqual(first.splitlines()[1], second.splitlines()[1])
        self.assertIn("AppPublisher=Example Publisher", first)
        self.assertIn("Languages\\german.isl", first)
        self.assertIn("{autodesktop}", first)
        with self.assertRaises(ValueError):
            installer_script(self.package, self.root, "Example", "1.0", options=BuildOptions(publisher="bad\x01value"))

    def test_exclusions_cannot_remove_binaries_and_symbols_are_archived_separately(self):
        (self.package / "app.exe").write_bytes(b"exe")
        (self.package / "app.pdb").write_bytes(b"symbols")
        (self.package / "test.lib").write_bytes(b"build-only")
        with self.assertRaisesRegex(ValueError, "runtime-sensitive"):
            prepare_package(self.package, BuildOptions(exclude_patterns=("*.exe",)))
        self.assertTrue((self.package / "app.exe").is_file())
        result = prepare_package(self.package, BuildOptions(archive_symbols=True, exclude_patterns=("*.lib",)))
        self.assertFalse((self.package / "app.pdb").exists())
        self.assertFalse((self.package / "test.lib").exists())
        with zipfile.ZipFile(result["symbols"]) as stream:
            self.assertEqual(stream.read("app.pdb"), b"symbols")
        self.assertTrue((self.package / "app.exe").is_file())

    def test_signing_requires_explicit_target_and_verifies_before_checksum(self):
        executable = self.package / "app.exe"
        executable.write_bytes(b"project")
        tool = self.root / "signtool.exe"
        tool.touch()
        options = BuildOptions(sign_tool=str(tool), sign_thumbprint="ab" * 20, sign_timestamp="https://timestamp.example.test")
        with patch("deployment.signing.run_tool", return_value={"status": "exited", "exit_code": 0}) as run:
            result = sign_file(executable, options)
        self.assertTrue(result["verified"])
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[1].kwargs["arguments"][:3], ("verify", "/pa", "/all"))
        self.assertTrue(Path(result["checksum"]).is_file())
        with patch("deployment.signing.sign_file") as sign:
            prepare_package(self.package, options)
        sign.assert_not_called()

    def test_existing_folder_packaging_never_removes_original_symbols_or_exclusions(self):
        (self.package / "app.pdb").write_bytes(b"symbols")
        (self.package / "test.lib").write_bytes(b"excluded")
        (self.package / "data.txt").write_bytes(b"data")
        result = artifact_from_folder(self.package, options=BuildOptions(output_format="zip", archive_symbols=True, exclude_patterns=("*.lib",)))
        self.assertEqual((self.package / "app.pdb").read_bytes(), b"symbols")
        self.assertEqual((self.package / "test.lib").read_bytes(), b"excluded")
        with zipfile.ZipFile(result["path"]) as archive:
            self.assertEqual(archive.namelist(), ["data.txt"])
        with zipfile.ZipFile(result["symbols"]) as archive:
            self.assertEqual(archive.read("app.pdb"), b"symbols")

    def test_app_local_runtime_uses_verified_redist_files_and_rejects_debug_crt(self):
        from test_deployment_features import write_pe
        write_pe(self.package / "app.exe", imports=("msvcp140.dll",))
        redist = self.root / "VS" / "Redist" / "Microsoft.VC143.CRT"
        write_pe(redist / "msvcp140.dll")
        options = BuildOptions(runtime_policy="app-local", runtime_redist=str(redist))
        with patch("deployment.runtimes.microsoft_binary_info", return_value={"status": "Valid", "version": "14.50"}) as check:
            result = prepare_runtime(self.package, None, None, options)
        self.assertEqual((self.package / "msvcp140.dll").read_bytes(), (redist / "msvcp140.dll").read_bytes())
        self.assertEqual(check.call_count, 2)
        self.assertEqual(result[0]["code"], "compiler-runtime-app-local")
        write_pe(self.package / "app.exe", imports=("msvcp140d.dll",))
        with self.assertRaisesRegex(ValueError, "Debug"):
            prepare_runtime(self.package, None, None, options)

    def test_redist_metadata_must_match_architecture_and_is_pinned_for_installer(self):
        from test_deployment_features import write_pe
        write_pe(self.package / "app.exe", imports=("vcruntime140.dll",))
        source = self.root / "vc_redist.exe"
        source.write_bytes(b"official fixture")
        options = BuildOptions(runtime_policy="redist", runtime_redist=str(source))
        metadata = {"description": "Microsoft Visual C++ Redistributable (x86)", "product": "Visual C++", "version": "14.50"}
        with patch("deployment.runtimes.microsoft_binary_info", return_value=metadata), self.assertRaisesRegex(ValueError, "architecture"):
            prepare_runtime(self.package, None, None, options)
        metadata["description"] = "Microsoft Visual C++ Redistributable (x64)"
        with patch("deployment.runtimes.microsoft_binary_info", return_value=metadata):
            prepare_runtime(self.package, None, None, options)
        script = installer_script(self.package, self.root, "Example", "1.0", options=options)
        self.assertIn('Verb: "runas"', script)
        self.assertIn("vc_redist.x64.exe", script)
        runtime = self.package / ".qt-runtime" / "vc_redist.x64.exe"
        runtime.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "checksum"):
            installer_script(self.package, self.root, "Example", "1.0", options=options)

    def test_installed_bin_layout_finds_its_runtime_manifest_and_rejects_wrong_generation(self):
        from test_deployment_features import write_pe
        runtime = self.package / "bin"
        write_pe(runtime / "app.exe", imports=("vcruntime140.dll",))
        source = self.root / "vc_redist.exe"
        source.write_bytes(b"official fixture")
        options = BuildOptions(runtime_policy="redist", runtime_redist=str(source))
        metadata = {"description": "Microsoft Visual C++ Redistributable (x64)", "product": "Visual C++", "version": "14.50"}
        with patch("deployment.runtimes.microsoft_binary_info", return_value=metadata):
            prepare_runtime(runtime, None, None, options)
        script = installer_script(self.package, self.root, "Example", "1.0", options=options)
        self.assertIn("bin\\.qt-runtime\\vc_redist.x64.exe", script)
        write_pe(runtime / "app.exe", imports=("msvcr120.dll",))
        with patch("deployment.runtimes.microsoft_binary_info", return_value=metadata), self.assertRaisesRegex(ValueError, "version"):
            prepare_runtime(runtime, None, None, options)

    def test_inno_timeout_preserves_clear_reason_and_does_not_publish_installer(self):
        tool = self.root / "ISCC.exe"
        tool.touch()
        (self.package / "app.exe").write_bytes(b"project")
        result = {"status": "timed_out", "exit_code": 1, "error": "Tool execution timed out after 0.1 seconds.", "output": ""}
        with patch("deployment.tools.run_tool", return_value=result), self.assertRaisesRegex(RuntimeError, "timed_out.*0.1 seconds"):
            create_artifact(self.package, format="inno", iscc=tool, options=BuildOptions(installer_timeout=0.1))
        self.assertFalse(list(self.root.glob("*-Setup*.exe")))

    def test_installer_signing_failure_cleans_only_new_final_name(self):
        tool = self.root / "ISCC.exe"
        tool.touch()
        old = self.root / "Example-Setup.exe"
        old.write_bytes(b"old signed installer")
        (self.package / "Example.exe").write_bytes(b"project")
        def compile(*_, arguments=(), **__):
            (Path(arguments[0]).parent / "setup.exe").write_bytes(b"new unsigned installer")
            return {"status": "exited", "exit_code": 0, "output": ""}
        options = BuildOptions(sign_thumbprint="ab" * 20)
        with patch("deployment.tools.run_tool", side_effect=compile), patch("deployment.signing.sign_file", side_effect=RuntimeError("certificate unavailable")), self.assertRaisesRegex(RuntimeError, "certificate unavailable"):
            create_artifact(self.package, format="inno", name="Example", options=options, iscc=tool)
        self.assertEqual(old.read_bytes(), b"old signed installer")
        self.assertEqual(list(self.root.glob("Example-Setup*.exe")), [old])

    def test_runtime_manifest_cannot_be_filtered(self):
        runtime = self.package / ".qt-runtime"
        runtime.mkdir()
        manifest = runtime / "redistributable.json"
        manifest.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "runtime-sensitive"):
            prepare_package(self.package, BuildOptions(exclude_patterns=("*.json",)))
        self.assertTrue(manifest.is_file())

    def test_redacted_secret_job_is_rejected_before_building(self):
        with self.assertRaisesRegex(ValueError, "redacted secret placeholders"):
            cli.run_job({"options": {"cmake_arguments": ["-DAPI_KEY=[redacted]"]}})


if __name__ == "__main__":
    unittest.main()
