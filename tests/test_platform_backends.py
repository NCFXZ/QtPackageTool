# SPDX-License-Identifier: GPL-3.0-or-later

import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from build import platforms
from build.options import BuildOptions


def write(path: Path, value=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(value, bytes):
        path.write_bytes(value)
    else:
        path.write_text(value, encoding="utf-8")
    return path


class PlatformBackendTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.project = write(self.root / "project/CMakeLists.txt")
        self.qt_bin = self.root / "Qt/6.5.3/android_arm64_v8a/bin"
        self.qt_bin.mkdir(parents=True)
        self.output = self.root / "output"
        self.output.mkdir()

    def environment(self, backend="android"):
        return {"ok": True, "backend": backend, "host": "Windows", "issues": [],
                "tools": {"cmake": str(self.root / "tools/cmake.exe"), "ninja": str(self.root / "tools/ninja.exe"),
                          "toolchain": str(self.qt_bin.parent / "lib/cmake/Qt6/qt.toolchain.cmake")},
                "environment": {}}

    def test_native_backends_require_their_real_host(self):
        for backend, host in (("linux", "Windows"), ("macos", "Linux")):
            with self.subTest(backend=backend), patch.object(platforms.platform, "system", return_value=host):
                report = platforms.inspect_platform_environment(self.project, self.qt_bin, BuildOptions(backend=backend), {})
                self.assertFalse(report["ok"])
                self.assertTrue(any("host" in message for message in report["issues"]))

    def test_missing_android_sdk_ndk_jdk_give_actionable_preflight(self):
        report = platforms.inspect_platform_environment(self.project, self.qt_bin, BuildOptions(backend="android"), {})
        for name in ("ANDROID_SDK_ROOT", "ANDROID_NDK_ROOT", "JAVA_HOME"):
            self.assertTrue(any(name in issue for issue in report["issues"]))
        self.assertFalse(report["ok"])

    def test_wasm_preflight_requires_activated_emscripten(self):
        report = platforms.inspect_platform_environment(self.project, self.qt_bin, BuildOptions(backend="wasm"), {})
        self.assertTrue(any("Emscripten" in issue for issue in report["issues"]))

    def test_wrong_kit_is_rejected_even_when_its_config_mentions_android(self):
        desktop = self.root / "Qt/6.5.3/msvc2019_64/bin"
        desktop.mkdir(parents=True)
        write(desktop.parent / "mkspecs/qconfig.pri", "QT_VERSION = 6.5.3\nQT_ARCH = x86_64\n")
        write(desktop.parent / "lib/cmake/Qt6/qt.toolchain.cmake", "if(ANDROID)\nendif()\nset(QT_QMAKE_TARGET_MKSPEC win32-msvc)\n")
        report = platforms.inspect_platform_environment(self.project, desktop, BuildOptions(backend="android"), {})
        self.assertFalse(report["ok"])
        self.assertTrue(any("targets windows, not android" in issue for issue in report["issues"]))

    def test_android_build_uses_qt_toolchain_and_apk_target_and_preserves_old_output(self):
        old = self.output / "project-android"
        write(old / "keep.txt", "old")
        commands = []
        def run(command, cwd, *args):
            commands.append(command)
            if "--build" in command:
                artifact = Path(cwd) / "android-build/build/outputs/apk/debug/app-debug.apk"
                artifact.parent.mkdir(parents=True)
                with zipfile.ZipFile(artifact, "w") as archive:
                    archive.writestr("AndroidManifest.xml", "manifest")
            return ""
        with patch.object(platforms, "inspect_platform_environment", return_value=self.environment()), patch.object(platforms, "_run", side_effect=run):
            output = platforms.run_platform_job(self.project, self.qt_bin, self.output, options=BuildOptions(backend="android"), jobs=3, log=lambda text: None)
        self.assertEqual(output.name, "project-android-2")
        self.assertEqual((old / "keep.txt").read_text(), "old")
        self.assertTrue(any(value.startswith("-DCMAKE_TOOLCHAIN_FILE=") for value in commands[0]))
        self.assertEqual(commands[1][-2:], ["--target", "apk"])
        self.assertTrue(list(output.rglob("*.apk")))
        metadata = json.loads((output / "QtPackageTool-platform-report.json").read_text())
        self.assertEqual(metadata["status"], "built")
        self.assertIn("have not been performed", metadata["verification"])

    def test_android_missing_or_invalid_bundle_cannot_succeed(self):
        build, package = self.root / "build", self.root / "package"
        build.mkdir(); package.mkdir()
        with self.assertRaisesRegex(ValueError, "no APK"):
            platforms._collect_outputs(build, package, "android", BuildOptions(backend="android"))
        write(build / "fake.apk", "not an archive")
        with self.assertRaisesRegex(ValueError, "valid APK"):
            platforms._collect_outputs(build, package, "android", BuildOptions(backend="android"))

    def test_wasm_copies_html_loader_data_and_resources_but_no_build_objects(self):
        build, package = self.root / "build", self.root / "package"
        for relative in ("app.html", "app.js", "app.wasm", "app.data", "qtloader.js", "images/logo.svg", "workers/app.worker.js", "CMakeFiles/main.o", "main.obj"):
            write(build / relative, "content")
        platforms._collect_outputs(build, package, "wasm", BuildOptions(backend="wasm"))
        self.assertTrue((package / "app.html").is_file())
        self.assertTrue((package / "workers/app.worker.js").is_file())
        self.assertTrue((package / "app.data").is_file())
        self.assertTrue((package / "images/logo.svg").is_file())
        self.assertFalse((package / "CMakeFiles").exists())
        self.assertFalse((package / "main.obj").exists())
        (build / "app.js").unlink()
        with self.assertRaisesRegex(ValueError, "loader is missing"):
            platforms._collect_outputs(build, self.root / "another", "wasm", BuildOptions(backend="wasm"))

    def test_configure_only_does_not_build_or_publish_a_fake_application(self):
        commands = []
        def run(command, cwd, *args):
            commands.append(command)
            write(Path(cwd) / ".cmake/api/v1/reply/target-app.json", json.dumps({"name": "app", "type": "SHARED_LIBRARY", "artifacts": [{"path": "libapp.so"}]}))
            return ""
        with patch.object(platforms, "inspect_platform_environment", return_value=self.environment()), patch.object(platforms, "_run", side_effect=run):
            output = platforms.run_platform_job(self.project, self.qt_bin, self.output, options=BuildOptions(backend="android", list_targets=True), log=lambda text: None)
        self.assertEqual(len(commands), 1)
        self.assertNotIn("--build", commands[0])
        self.assertEqual(json.loads((output / "available-targets.json").read_text()), {"app": ["libapp.so"]})
        self.assertEqual(json.loads((output / "QtPackageTool-platform-report.json").read_text())["status"], "configured")

    def test_failed_build_retains_diagnostics_and_never_overwrites_a_package(self):
        old = write(self.output / "project-android/old.txt", "old")
        with patch.object(platforms, "inspect_platform_environment", return_value=self.environment()), patch.object(platforms, "_run", side_effect=RuntimeError("SDK mismatch")):
            with self.assertRaisesRegex(RuntimeError, "SDK mismatch"):
                platforms.run_platform_job(self.project, self.qt_bin, self.output, options=BuildOptions(backend="android"), log=lambda text: None)
        failed = list(self.output.glob(".qt-platform-*/QtPackageTool-platform-report.json"))
        self.assertEqual(len(failed), 1)
        self.assertEqual(json.loads(failed[0].read_text())["status"], "failed")
        self.assertEqual(old.read_text(), "old")

    def test_native_resource_only_install_is_not_success(self):
        build, package = self.root / "build", self.root / "package"
        build.mkdir()
        write(package / "LICENSE.txt", "license")
        with self.assertRaisesRegex(ValueError, "no native executable"):
            platforms._collect_outputs(build, package, "linux", BuildOptions(backend="linux"))

    def test_cancellation_before_mutation(self):
        with patch.object(platforms, "inspect_platform_environment", return_value=self.environment()):
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                platforms.run_platform_job(self.project, self.qt_bin, self.output, options=BuildOptions(backend="android"), cancel_check=lambda: (_ for _ in ()).throw(RuntimeError("cancelled")))
        self.assertEqual(list(self.output.iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "Uses the native Windows Job Object runner")
    def test_native_runner_bounds_output_and_cancels_descendants(self):
        text = platforms._run([sys.executable, "-u", "-c", "print('x'*300000); print('DONE')"], self.root, dict(os.environ), None, lambda text: None, 120)
        self.assertLessEqual(len(text), platforms._LIMIT)
        self.assertIn("DONE", text)
        marker, started = self.root / "orphan.txt", self.root / "started.txt"
        child = f"import time; from pathlib import Path; time.sleep(0.8); Path({str(marker)!r}).write_text('orphan')"
        parent = f"import subprocess,sys,time; from pathlib import Path; subprocess.Popen([sys.executable,'-c',{child!r}]); Path({str(started)!r}).write_text('started'); time.sleep(30)"
        deadline = time.monotonic() + 5
        def cancel():
            if started.exists():
                raise RuntimeError("cancelled by test")
            if time.monotonic() > deadline:
                raise RuntimeError("process startup timed out")
        with self.assertRaisesRegex(RuntimeError, "cancelled by test"):
            platforms._run([sys.executable, "-u", "-c", parent], self.root, dict(os.environ), cancel, lambda text: None, 120)
        time.sleep(1)
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
