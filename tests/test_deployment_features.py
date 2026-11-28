# SPDX-License-Identifier: GPL-3.0-or-later

import hashlib
import json
import os
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication
from deployment.artifacts import create_artifact, installer_script
from deployment.diagnostics import check_special_modules, resolve_third_party
from deployment.pe import read_pe_dependencies, read_pe_imports
from deployment.legacy import deploy_legacy
from deployment.reports import redact_metadata, write_report
from deployment.runtime_dependencies import qml_runtime_dirs, validate_startup_libraries
from deployment.smoke import controlled_environment, run_smoke


def write_pe(path, imports=(), delayed=(), machine=0x8664, legacy_delay=False):
    data = bytearray(0x800)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    optional = 0x98
    pe32 = machine == 0x14C
    optional_size, directory = (224, 96) if pe32 else (240, 112)
    struct.pack_into("<HHIIIHH", data, 0x84, machine, 1, 0, 0, 0, optional_size, 0)
    struct.pack_into("<H", data, optional, 0x10B if pe32 else 0x20B)
    image_base = 0x400000 if pe32 else 0x140000000
    struct.pack_into("<I" if pe32 else "<Q", data, optional + (28 if pe32 else 24), image_base)
    struct.pack_into("<I", data, optional + directory - 4, 16)
    struct.pack_into("<III", data, optional + optional_size + 12, 0x1000, 0x600, 0x200)
    if imports:
        struct.pack_into("<II", data, optional + directory + 8, 0x1000, (len(imports) + 1) * 20)
        for index, name in enumerate(imports):
            offset = 0x400 + index * 48
            struct.pack_into("<5I", data, 0x200 + index * 20, 0, 0, 0, offset + 0xE00, 0)
            encoded = name.encode("ascii") + b"\0"
            data[offset:offset + len(encoded)] = encoded
    if delayed:
        struct.pack_into("<II", data, optional + directory + 13 * 8, 0x1100, (len(delayed) + 1) * 32)
        for index, name in enumerate(delayed):
            offset = 0x500 + index * 48
            reference = offset + 0xE00 + (image_base if legacy_delay else 0)
            struct.pack_into("<8I", data, 0x300 + index * 32, 0 if legacy_delay else 1, reference, 0, 0, 0, 0, 0, 0)
            encoded = name.encode("ascii") + b"\0"
            data[offset:offset + len(encoded)] = encoded
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class DeploymentFeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.package = self.root / "package"
        self.package.mkdir()

    def test_delay_imports_are_separate_and_legacy_va_is_supported(self):
        for machine, legacy in ((0x8664, False), (0x14C, False), (0x14C, True)):
            with self.subTest(machine=machine, legacy=legacy):
                executable = write_pe(self.package / "app.exe", ("KERNEL32.dll",), ("optional.dll",), machine, legacy)
                result = read_pe_dependencies(executable)
                self.assertEqual(result.machine, machine)
                self.assertEqual(result.imports, ("KERNEL32.dll",))
                self.assertEqual(result.delay_imports, ("optional.dll",))
                self.assertEqual(read_pe_imports(executable), (machine, ["KERNEL32.dll"]))

    def test_malformed_delay_reference_and_directory_are_rejected(self):
        executable = write_pe(self.package / "app.exe", delayed=("bad.dll",))
        data = bytearray(executable.read_bytes())
        struct.pack_into("<I", data, 0x304, 0xFFFFFFF0)
        executable.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "outside the PE sections"):
            read_pe_dependencies(executable)
        write_pe(executable, delayed=("../bad.dll",))
        with self.assertRaisesRegex(ValueError, "Invalid delay imported"):
            read_pe_dependencies(executable)

    def test_explicit_dependency_resolution_is_recursive_and_records_source(self):
        executable = write_pe(self.package / "app.exe", ("first.dll",), ("optional.dll",))
        search = self.root / "libraries"
        write_pe(search / "nested" / "first.dll", ("second.dll",))
        write_pe(search / "second.dll")
        issues = resolve_third_party(self.package, [search])
        self.assertTrue((self.package / "first.dll").is_file())
        self.assertTrue((self.package / "second.dll").is_file())
        copied = [item for item in issues if item["code"] == "copied-dll"]
        self.assertEqual({item["library"] for item in copied}, {"first.dll", "second.dll"})
        missing = next(item for item in issues if item["code"] == "missing-dll")
        self.assertEqual((missing["severity"], missing["delayed"]), ("warning", True))
        self.assertEqual(read_pe_dependencies(executable).imports, ("first.dll",))

    def test_conflicting_search_results_and_wrong_architecture_are_rejected(self):
        write_pe(self.package / "app.exe", ("same.dll",))
        first, second = self.root / "first", self.root / "second"
        write_pe(first / "same.dll")
        binary = write_pe(second / "same.dll", ("another.dll",))
        with self.assertRaisesRegex(ValueError, "Conflicting DLLs"):
            resolve_third_party(self.package, [first, second])
        write_pe(binary, machine=0x14C)
        with self.assertRaisesRegex(ValueError, "architecture mismatch"):
            resolve_third_party(self.package, [second])
        self.assertFalse((self.package / "same.dll").exists())

    def test_compiler_runtime_is_not_copied_from_developer_directory(self):
        write_pe(self.package / "app.exe", ("vcruntime140d.dll",))
        search = self.root / "developer"
        write_pe(search / "vcruntime140d.dll")
        with patch("deployment.diagnostics._system_library", return_value=False):
            issues = resolve_third_party(self.package, [search])
        self.assertEqual(issues[0]["code"], "compiler-runtime")
        self.assertFalse((self.package / "vcruntime140d.dll").exists())

    def test_unused_sql_plugin_is_optional_but_explicit_selection_is_required(self):
        write_pe(self.package / "app.exe")
        plugin = write_pe(self.package / "sqldrivers" / "qsqlpsql.dll", ("LIBPQ.dll",))
        optional = resolve_third_party(self.package, [])
        missing = next(item for item in optional if item.get("library") == "LIBPQ.dll")
        self.assertEqual(missing["severity"], "warning")
        self.assertFalse(missing["required"])
        selected = resolve_third_party(self.package, [], required_binaries=(plugin,))
        missing = next(item for item in selected if item.get("library") == "LIBPQ.dll")
        self.assertEqual(missing["severity"], "error")
        self.assertTrue(missing["required"])

    def test_dependency_first_seen_as_optional_is_upgraded_by_required_chain(self):
        write_pe(self.package / "app.exe", ("shared.dll",))
        write_pe(self.package / "shared.dll", ("absent.dll",))
        write_pe(self.package / "sqldrivers" / "optional.dll", ("shared.dll",))
        issues = resolve_third_party(self.package, [])
        missing = [item for item in issues if item.get("library") == "absent.dll"]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["severity"], "error")

    def test_webengine_resources_are_checked_without_requiring_absent_modules(self):
        qt_bin = self.root / "Qt" / "bin"
        qt_bin.mkdir(parents=True)
        self.assertFalse(any(item["severity"] == "error" for item in check_special_modules(self.package, qt_bin)))
        write_pe(self.package / "Qt6WebEngineCore.dll")
        resources = qt_bin.parent / "resources"
        resources.mkdir()
        (resources / "qtwebengine_resources.pak").write_bytes(b"resource")
        issues = check_special_modules(self.package, qt_bin)
        self.assertEqual({item["code"] for item in issues if item["severity"] == "error"},
                         {"webengine-process", "webengine-resource", "webengine-locales"})
        write_pe(self.package / "QtWebEngineProcess.exe")
        (self.package / "qtwebengine_resources.pak").write_bytes(b"resource")
        locales = self.package / "translations" / "qtwebengine_locales"
        locales.mkdir(parents=True)
        (locales / "en-US.pak").write_bytes(b"locale")
        self.assertFalse(any(item["severity"] == "error" for item in check_special_modules(self.package, qt_bin)))

    def test_reports_hash_files_escape_html_redact_secrets_and_preserve_user_files(self):
        source = self.package / "data.txt"
        source.write_text("中文<&>", encoding="utf-8")
        (self.package / "QtPackageTool-report.json").write_text("user data", encoding="utf-8")
        report = write_report(self.package, {"password": "private", "project": "<script>alert(1)</script>",
                                            "commands": ["tool", "--token", "private-token", "-DAPI_KEY=private-key"]},
                              diagnostics=[{"severity": "info", "message": "<unsafe>"}])
        payload = json.loads(report.read_text(encoding="utf-8"))
        entry = next(item for item in payload["files"] if item["path"] == "data.txt")
        self.assertEqual(entry["sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
        self.assertEqual(payload["metadata"]["password"], "[redacted]")
        self.assertEqual(payload["metadata"]["commands"][2], "[redacted]")
        self.assertNotIn("private-key", report.read_text(encoding="utf-8"))
        document = report.with_suffix(".html").read_text(encoding="utf-8")
        self.assertNotIn("<script>", document)
        self.assertNotIn("<unsafe>", document)
        self.assertEqual((self.package / "QtPackageTool-report.json").read_text(), "user data")

    def test_command_string_and_log_secrets_are_redacted(self):
        metadata = {"commands": [{"arguments": ["-DAPI_KEY=first", "--token", "second"]}],
                    "log_tail": ['tool --token third --password "two words" -DAPI_KEY=fourth',
                                 "tool --api-key=fifth; next", "URL https://host/path?access_token=sixth&mode=ok"]}
        filtered = json.dumps(redact_metadata(metadata))
        for secret in ("first", "second", "third", "two words", "fourth", "fifth", "sixth"):
            self.assertNotIn(secret, filtered)
        self.assertIn("mode=ok", filtered)

    def test_zip_contains_only_package_bytes_and_never_overwrites_old_output(self):
        nested = self.package / "中文" / "data.bin"
        nested.parent.mkdir()
        nested.write_bytes(bytes(range(256)))
        first = create_artifact(self.package, name="Example")
        original = first.read_bytes()
        second = create_artifact(self.package, name="Example")
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), original)
        with zipfile.ZipFile(second) as archive:
            self.assertEqual(archive.namelist(), ["中文/data.bin"])
            self.assertEqual(archive.read("中文/data.bin"), nested.read_bytes())
        with self.assertRaisesRegex(ValueError, "filename"):
            create_artifact(self.package, name="../escape")

    def test_webengine_paths_follow_qt_conf_instead_of_any_matching_filename(self):
        qt_bin = self.root / "Qt" / "bin"
        qt_bin.mkdir(parents=True)
        write_pe(self.package / "Qt6WebEngineCore.dll")
        (self.package / "qt.conf").write_text("[Paths]\nPrefix=content\nLibraryExecutables=helpers\nTranslations=translations\n", encoding="utf-8")
        write_pe(self.package / "QtWebEngineProcess.exe")
        self.assertIn("webengine-process", {item["code"] for item in check_special_modules(self.package, qt_bin) if item["severity"] == "error"})
        write_pe(self.package / "content" / "helpers" / "QtWebEngineProcess.exe")
        locales = self.package / "content" / "translations" / "qtwebengine_locales"
        locales.mkdir(parents=True)
        (locales / "en-US.pak").write_bytes(b"locale")
        self.assertFalse(any(item["severity"] == "error" for item in check_special_modules(self.package, qt_bin)))

    def test_qt4_deploys_matching_plugins_qml_and_transitive_dependencies(self):
        qt_bin = self.root / "Qt4" / "bin"
        write_pe(qt_bin / "QtCore4.dll")
        write_pe(qt_bin / "QtGui4.dll", ("QtCore4.dll",))
        write_pe(qt_bin / "QtDeclarative4.dll", ("QtGui4.dll",))
        write_pe(qt_bin / "vendor.dll")
        plugin_root = qt_bin.parent / "plugins" / "imageformats"
        write_pe(plugin_root / "qjpeg4.dll", ("QtGui4.dll", "vendor.dll"))
        write_pe(plugin_root / "qjpegd4.dll", ("QtGuid4.dll",))
        imports = qt_bin.parent / "imports" / "Example"
        imports.mkdir(parents=True)
        (imports / "qmldir").write_text("plugin example\n", encoding="utf-8")
        write_pe(imports / "example.dll", ("QtDeclarative4.dll",))
        write_pe(imports / "exampled.dll", ("QtDeclaratived4.dll",))
        write_pe(self.package / "app.exe", ("QtDeclarative4.dll",))
        issues = deploy_legacy(self.package, qt_bin)
        self.assertTrue((self.package / "QtCore4.dll").is_file())
        self.assertTrue((self.package / "vendor.dll").is_file())
        self.assertTrue((self.package / "imageformats" / "qjpeg4.dll").is_file())
        self.assertFalse((self.package / "imageformats" / "qjpegd4.dll").exists())
        self.assertTrue((self.package / "imports" / "Example" / "example.dll").is_file())
        self.assertFalse((self.package / "imports" / "Example" / "exampled.dll").exists())
        self.assertIn("Imports=imports", (self.package / "qt.conf").read_text())
        self.assertEqual(qml_runtime_dirs(self.package, 4), [self.package, self.package / "imports"])
        self.assertIn("qt4-validation", {item["code"] for item in issues})

    def test_qt4_preserves_user_configuration_and_uses_its_plugin_directory(self):
        qt_bin = self.root / "Qt4" / "bin"
        write_pe(qt_bin / "QtCored4.dll")
        write_pe(qt_bin / "QtGuid4.dll", ("QtCored4.dll",))
        write_pe(qt_bin.parent / "plugins" / "imageformats" / "qjpegd4.dll", ("QtGuid4.dll",))
        write_pe(qt_bin.parent / "plugins" / "imageformats" / "qjpeg4.dll", ("QtGui4.dll",))
        write_pe(self.package / "app.exe", ("QtGuid4.dll",))
        original = "[Paths]\nPrefix=content\nPlugins=plugins\nImports=modules\n"
        (self.package / "qt.conf").write_text(original, encoding="utf-8")
        deploy_legacy(self.package, qt_bin, configuration="Debug")
        self.assertEqual((self.package / "qt.conf").read_text(), original)
        self.assertTrue((self.package / "content" / "plugins" / "imageformats" / "qjpegd4.dll").is_file())
        self.assertFalse((self.package / "imageformats").exists())

    def test_static_deployment_warns_about_linked_plugins_and_rejects_shared_qt(self):
        qt_bin = self.root / "staticQt" / "bin"
        write_pe(qt_bin / "vendor.dll")
        write_pe(self.package / "app.exe", ("vendor.dll",))
        issues = deploy_legacy(self.package, qt_bin, static=True)
        self.assertIn("static-plugins", {item["code"] for item in issues})
        self.assertTrue((self.package / "vendor.dll").is_file())
        self.assertFalse((self.package / "qt.conf").exists())
        write_pe(self.package / "app.exe", ("Qt6Core.dll",))
        with self.assertRaisesRegex(ValueError, "imports a shared Qt runtime"):
            deploy_legacy(self.package, qt_bin, static=True)

    def test_install_tree_allows_qml_prefix_but_dlls_use_the_real_loader_search(self):
        binaries = self.package / "bin"
        executable = write_pe(binaries / "app.exe", ("required.dll",))
        qml = self.package / "qml"
        qml.mkdir()
        (binaries / "qt.conf").write_text("[Paths]\nPrefix=..\nQmlImports=qml\n", encoding="utf-8")
        self.assertEqual(qml_runtime_dirs(binaries, 6, package_root=self.package), [binaries, qml])
        self.assertEqual(qml_runtime_dirs(binaries, 6), [binaries])
        write_pe(self.package / "lib" / "required.dll")
        with self.assertRaisesRegex(ValueError, "Required DLLs missing"):
            validate_startup_libraries(executable, lambda: None, package_root=self.package)
        write_pe(binaries / "required.dll")
        validate_startup_libraries(executable, lambda: None, package_root=self.package)

    def test_install_tree_dependency_copy_targets_executable_directory(self):
        binaries = self.package / "bin"
        executable = write_pe(binaries / "app.exe", ("required.dll",))
        search = self.root / "third-party"
        write_pe(search / "required.dll")
        issues = resolve_third_party(self.package, [search], runtime_directory=binaries)
        self.assertTrue((binaries / "required.dll").is_file())
        self.assertFalse((self.package / "required.dll").exists())
        self.assertEqual(next(item for item in issues if item["code"] == "copied-dll")["destination"], "bin/required.dll")
        validate_startup_libraries(executable, lambda: None, package_root=self.package)

    def test_cancelled_archive_cleans_only_its_own_output(self):
        (self.package / "data.bin").write_bytes(b"A" * 1024)
        calls = []
        def cancel():
            calls.append(True)
            if len(calls) == 4:
                raise RuntimeError("cancelled")
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            create_artifact(self.package, cancel_check=cancel)
        self.assertFalse(list(self.root.glob("*.zip")))
        self.assertTrue((self.package / "data.bin").is_file())

    def test_installer_script_is_per_user_and_rejects_injected_values(self):
        (self.package / "app.exe").touch()
        script = installer_script(self.package, self.root, "Example", "1.2.3")
        self.assertIn("PrivilegesRequired=lowest", script)
        self.assertIn("DefaultDirName={localappdata}", script)
        self.assertIn("AppId={{", script)
        with self.assertRaises(ValueError):
            installer_script(self.package, self.root, "Name\n[Run]", "1.0")
        with self.assertRaises(ValueError):
            installer_script(self.package, self.root, "Name", "1.0\n[Run]")
        (self.package / "app.exe").unlink()
        (self.package / "bin").mkdir()
        (self.package / "bin" / "Example.exe").touch()
        script = installer_script(self.package, self.root, "Example", "1.0")
        self.assertIn('Filename: "{app}\\bin\\Example.exe"', script)
        self.assertIn('WorkingDir: "{app}\\bin"', script)

    def test_controlled_startup_clears_developer_qt_paths_and_reports_nonzero_exit(self):
        with patch.dict(os.environ, {"QT_PLUGIN_PATH": "C:\\developer", "QML2_IMPORT_PATH": "C:\\developer", "PATH": "C:\\Qt\\bin"}):
            environment = controlled_environment(Path(sys.executable))
            self.assertNotIn("QT_PLUGIN_PATH", environment)
            self.assertNotIn("QML2_IMPORT_PATH", environment)
            self.assertNotIn("C:\\Qt\\bin", environment["PATH"])
            result = run_smoke(Path(sys.executable), arguments=("-c", "import os,sys; print('ok'); sys.exit(3)"), timeout=3)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["exit_code"], 3)
        self.assertIn("ok", result["output"])

    def test_startup_observation_stops_the_process_tree_and_reports_cancellation(self):
        result = run_smoke(Path(sys.executable), arguments=("-c", "import time; time.sleep(10)"), timeout=0.15)
        self.assertEqual(result["status"], "running")
        self.assertLess(result["duration"], 2)
        started = []
        def cancel():
            started.append(True)
            if len(started) > 1:
                raise RuntimeError("cancel requested")
        result = run_smoke(Path(sys.executable), arguments=("-c", "import time; time.sleep(10)"), timeout=3, cancel_check=cancel)
        self.assertEqual(result["status"], "cancelled")
        self.assertIn("cancel requested", result["error"])

    def test_real_inno_compiles_a_project_installer_without_installing_it(self):
        compiler = ROOT / "logs" / "tools" / "inno6" / "ISCC.exe"
        if not compiler.is_file():
            self.skipTest("Inno Setup 6 is not available")
        # Inno's native compiler cannot write Codex's virtualized system TEMP;
        # use an owned workspace directory, just like a real output selection.
        with tempfile.TemporaryDirectory(prefix="deployment-inno-", dir=ROOT / "logs") as temporary:
            package = Path(temporary) / "package"
            write_pe(package / "bin" / "Example.exe")
            (package / "data.txt").write_text("hello", encoding="utf-8")
            output = create_artifact(package, format="inno", version="1.0.0", iscc=compiler)
            self.assertTrue(output.is_file())
            self.assertTrue(output.name.startswith("Example-Setup"))
            self.assertEqual(output.read_bytes()[:2], b"MZ")
            self.assertGreater(output.stat().st_size, 10000)


if __name__ == "__main__":
    unittest.main()
