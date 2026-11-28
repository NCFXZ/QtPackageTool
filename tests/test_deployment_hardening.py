# SPDX-License-Identifier: GPL-3.0-or-later

import json
import hashlib
import os
import sys
import tempfile
import subprocess
import unittest
import stat
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from deployment.reports import redact_metadata, sanitize_text, write_report
from deployment.diagnostics import _digest, check_special_modules, resolve_third_party
from deployment.legacy import deploy_legacy
from deployment.qt_config import read_qt_paths, runtime_path
from deployment.runtime_dependencies import qml_runtime_dirs, validate_startup_libraries
from test_deployment_features import write_pe
from build.paths import deployment_path, is_safe_reparse_info, source_file
from build import qml
from app.installer import launch_delta_update
from app.metadata import APP_VERSION, FILE_MANIFEST_NAME, UPDATER_NAME


class DeploymentHardeningTests(unittest.TestCase):
    def test_metadata_and_artifact_helpers_do_not_import_qt_on_native_backends(self):
        script = (f"import sys;sys.path.insert(0,{str(ROOT / 'src')!r});"
                  "import deployment.reports,deployment.diagnostics,deployment.qt_config,deployment.artifacts,deployment.signing;"
                  "assert not any(name == 'PyQt6' or name.startswith('PyQt6.') for name in sys.modules)")
        result = subprocess.run([sys.executable, "-I", "-B", "-S", "-c", script], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_update_handoff_allows_known_cloud_files_and_rejects_unknown_tags(self):
        for tag, allowed in ((0x9000601A, True), (0x80001234, False)):
            with self.subTest(tag=hex(tag)), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                app, work = root / "app", root / "download"
                app.mkdir()
                work.mkdir()
                helper = app / UPDATER_NAME
                helper.write_bytes(b"synthetic helper")
                (app / FILE_MANIFEST_NAME).write_text(json.dumps({"schema": 1, "version": APP_VERSION, "files": [
                    {"path": UPDATER_NAME, "size": helper.stat().st_size, "sha256": hashlib.sha256(helper.read_bytes()).hexdigest()}]}), encoding="utf-8")
                archive = work / "delta.zip"
                archive.write_bytes(b"delta")
                release = SimpleNamespace(version="1.0.1", url="https://github.com/official/setup.exe", size=10, sha256="a" * 64,
                                          delta=SimpleNamespace(size=5, sha256="b" * 64), file_manifest=SimpleNamespace(url="https://github.com/official/files.json", size=10, sha256="c" * 64))
                original = Path.lstat
                def cloud_status(path, *args, **kwargs):
                    info = original(path, *args, **kwargs)
                    if path == app or path == helper or path == app / FILE_MANIFEST_NAME:
                        return SimpleNamespace(st_mode=info.st_mode, st_size=info.st_size,
                                               st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT, st_reparse_tag=tag)
                    return info
                with patch.object(Path, "lstat", cloud_status), patch("app.installer.QProcess.startDetached", return_value=(True, 123)) as start:
                    if allowed:
                        self.assertTrue(launch_delta_update(archive, release, app, 42))
                        self.assertTrue((work / UPDATER_NAME).is_file())
                    else:
                        with self.assertRaisesRegex(ValueError, "unsupported reparse"):
                            launch_delta_update(archive, release, app, 42)
                        start.assert_not_called()
                        self.assertEqual(list(work.iterdir()), [archive])

    def test_known_data_reparse_tags_are_allowed_and_unknown_or_redirecting_tags_rejected(self):
        allowed = [0x9000001A + (index << 12) for index in range(16)] + [0x9000001C, 0x80000017, 0x80000013]
        rejected = [0, 0xA000000C, 0xA0000003, 0x8000001B, 0x80001234, 0xA0000022]
        for tag in allowed + rejected:
            info = SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT, st_reparse_tag=tag)
            with self.subTest(tag=hex(tag)):
                self.assertEqual(is_safe_reparse_info(info), tag in allowed)
        self.assertTrue(is_safe_reparse_info(SimpleNamespace(st_mode=stat.S_IFREG)))
        self.assertFalse(is_safe_reparse_info(SimpleNamespace(st_mode=stat.S_IFLNK)))

    def test_nested_cli_arguments_do_not_hide_the_following_unrelated_option(self):
        result = redact_metadata(["--cmake-arg=-DAPI_KEY=export-secret", "--smoke-timeout=0.25"])
        self.assertNotIn("export-secret", repr(result))
        self.assertEqual(result[1], "--smoke-timeout=0.25")

    def test_plugin_sibling_dll_is_copied_to_the_loader_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary)
            app = write_pe(package / "app.exe")
            plugin = write_pe(package / "plugins" / "feature.dll", ("vendor.dll",))
            sibling = write_pe(package / "plugins" / "vendor.dll")
            with self.assertRaisesRegex(ValueError, "Required DLLs missing"):
                validate_startup_libraries(app, lambda: None, plugins=(plugin,))
            issues = resolve_third_party(package, [], required_binaries=(plugin,))
            copied = next(item for item in issues if item.get("code") == "copied-dll")
            self.assertEqual(copied["destination"], "vendor.dll")
            self.assertEqual((package / "vendor.dll").read_bytes(), sibling.read_bytes())
            validate_startup_libraries(app, lambda: None, plugins=(plugin,))

    def test_qt_configuration_uses_one_qsettings_parser_for_lists_and_quotes(self):
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary)
            (package / "qt.conf").write_text('[Paths]\nPrefix="content,files"\nQmlImports=modules, extra\nLibraryExecutables=helpers\n', encoding="utf-8")
            for relative in ("content,files/modules", "content,files/extra"):
                (package / relative).mkdir(parents=True)
            paths = read_qt_paths(package, 6)
            self.assertEqual(paths["prefix"], "content,files")
            self.assertEqual(paths["qmlimports"], ["modules", "extra"])
            self.assertEqual(runtime_path(package, package, paths, "libraryexecutables", "."), package / "content,files" / "helpers")
            self.assertEqual(qml_runtime_dirs(package, 6), [package, package / "content,files" / "modules", package / "content,files" / "extra"])

    def test_legacy_staging_defers_third_party_missing_until_final_validation(self):
        for static in (False, True):
            with self.subTest(static=static), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                package, qt_bin, search = root / "package", root / "Qt4" / "bin", root / "vendor"
                qt_bin.mkdir(parents=True)
                write_pe(package / "app.exe", ("vendor.dll",) if static else ("QtCore4.dll", "vendor.dll"))
                write_pe(qt_bin / "QtCore4.dll")
                write_pe(search / "vendor.dll")
                issues = deploy_legacy(package, qt_bin, static=static)
                self.assertFalse(any(item.get("code") == "missing-dll" for item in issues))
                missing = resolve_third_party(package, [])
                self.assertTrue(any(item.get("severity") == "error" and item.get("library") == "vendor.dll" for item in missing))
                resolved = resolve_third_party(package, [search])
                self.assertTrue((package / "vendor.dll").is_file())
                self.assertFalse(any(item.get("severity") == "error" for item in resolved))

    def test_webengine_uses_deployed_runtime_mode_for_release_only_kits(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package, qt_bin = root / "package", root / "Qt" / "bin"
            qt_bin.mkdir(parents=True)
            write_pe(package / "Qt6WebEngineCore.dll")
            write_pe(package / "QtWebEngineProcess.exe")
            for parent in (qt_bin.parent / "resources", package / "resources", package / "translations" / "qtwebengine_locales"):
                parent.mkdir(parents=True)
            for name in ("qtwebengine_resources.pak", "v8_context_snapshot.bin"):
                (qt_bin.parent / "resources" / name).write_bytes(b"resource")
                (package / "resources" / name).write_bytes(b"resource")
            (qt_bin.parent / "resources" / "v8_context_snapshot.debug.bin").write_bytes(b"debug")
            (package / "translations" / "qtwebengine_locales" / "en-US.pak").write_bytes(b"locale")
            issues = check_special_modules(package, qt_bin, configuration="Debug")
            self.assertFalse(any(item["severity"] == "error" for item in issues))

    def test_qml_external_plain_file_and_qmldir_layout_are_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project, external, build = root / "project", root / "external", root / "build"
            for folder in (project, external, build):
                folder.mkdir()
            source = external / "Main.qml"
            source.write_text("import QtQuick\nItem {}", encoding="utf-8")
            (external / "qmldir").write_text("module External", encoding="utf-8")
            (project / "app.qrc").write_text('<RCC><qresource><file>../external/Main.qml</file></qresource></RCC>', encoding="utf-8")
            sources = qml.read_resource_sources(project, ["app.qrc"], lambda: None)
            self.assertEqual(sources, {source.resolve()})
            copied = qml.copy_sources(sources, build, None, lambda: None)
            self.assertEqual((copied / "0" / "Main.qml").read_bytes(), source.read_bytes())
            self.assertTrue((copied / "0" / "qmldir").is_file())

    def test_qml_source_link_checks_cover_files_qmldir_and_ancestors(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "Main.qml"
            source.write_text("Item {}", encoding="utf-8")
            original = Path.lstat
            for linked in (source, root):
                def status(path, *args, **kwargs):
                    if path == linked:
                        return SimpleNamespace(st_mode=stat.S_IFLNK, st_reparse_tag=0xA000000C)
                    return original(path, *args, **kwargs)
                with self.subTest(linked=linked), patch.object(Path, "lstat", status):
                    with self.assertRaisesRegex(ValueError, "Linked"):
                        source_file(source)
            (root / "qmldir").write_text("module Example", encoding="utf-8")
            build = root / "build"
            build.mkdir()
            with patch("build.qml.source_file", side_effect=lambda path: (_ for _ in ()).throw(ValueError("Linked qmldir")) if path.name == "qmldir" else path):
                with self.assertRaisesRegex(ValueError, "Linked qmldir"):
                    qml.copy_sources([source], build, None, lambda: None)

    def test_deployment_destinations_reject_control_characters_early(self):
        with tempfile.TemporaryDirectory() as temporary:
            for character in ("\0", "\n", "\r", "\x1f"):
                with self.subTest(character=repr(character)), self.assertRaisesRegex(ValueError, "Invalid path"):
                    deployment_path(Path(temporary), f"folder/file{character}.txt")

    def test_crt_requirement_does_not_disappear_on_a_developer_machine(self):
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary)
            write_pe(package / "app.exe", ("vcruntime140.dll",))
            for installed in (False, True):
                with self.subTest(installed=installed), patch("deployment.diagnostics._system_library", return_value=installed):
                    issues = resolve_third_party(package, [])
                    runtime = next(item for item in issues if item["code"] == "compiler-runtime")
                    self.assertEqual(runtime["provision"], "target-system")
                    self.assertEqual(runtime["severity"], "warning")
                    self.assertEqual(runtime["host_available"], installed)

    def test_packaged_crt_is_distinguished_from_host_only_crt(self):
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary)
            write_pe(package / "app.exe", ("vcruntime140.dll",))
            write_pe(package / "vcruntime140.dll")
            runtime = next(item for item in resolve_third_party(package, []) if item["code"] == "compiler-runtime")
            self.assertEqual((runtime["provision"], runtime["severity"]), ("package", "info"))

    def test_dependency_hash_checks_cancellation_before_and_during_reads(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "large.dll"
            path.write_bytes(b"x" * (3 * 1024 * 1024))
            calls = []
            def cancel():
                calls.append(True)
                if len(calls) == 2:
                    raise InterruptedError("cancelled")
            with self.assertRaises(InterruptedError):
                _digest(path, cancel)
            self.assertEqual(len(calls), 2)

    def test_secret_arguments_are_hidden_at_argv_boundaries(self):
        values = ["-DPASSWORD=two word password", "-DMY_API_KEY:STRING=a=;:& b", "--access-token", "prefix secret value", "/p", "certificate password", "--ordinary=kept"]
        result = redact_metadata(values)
        self.assertEqual(result, ["-DPASSWORD=[redacted]", "-DMY_API_KEY:STRING=[redacted]", "--access-token", "[redacted]", "/p", "[redacted]", "--ordinary=kept"])
        self.assertEqual(values[0], "-DPASSWORD=two word password")

    def test_text_redaction_is_conservative_for_multiword_secrets(self):
        for text, secret in (("failed: -DPASSWORD=two word password", "word password"),
                             ('--access-token "a b;:&" --other=kept', "a b;:&"),
                             ("signtool /p certificate password", "certificate password"),
                             ("https://host/path?access_token=abc&x=1", "abc")):
            with self.subTest(text=text):
                result = sanitize_text(text)
                self.assertNotIn(secret, result)
                self.assertIn("[redacted]", result)
        url = sanitize_text("-DREPOSITORY_URL=https://build-user:synthetic-basic-password@host/path?mode=ok")
        self.assertNotIn("synthetic-basic-password", url)
        self.assertIn("https://[redacted]@host/path?mode=ok", url)
        rendered = "Running: ['-DAPI_KEY=[redacted]', '--ordinary=kept']"
        self.assertEqual(sanitize_text(rendered), rendered)

    def test_reports_redact_both_human_and_machine_readable_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary)
            (package / "app.exe").write_bytes(b"synthetic")
            report = write_report(package, {"arguments": ["--access-token", "synthetic multiword credential"], "nested": {"api_key": "synthetic other credential"}})
            for path in (report, report.with_suffix(".html")):
                content = path.read_text(encoding="utf-8")
                self.assertNotIn("synthetic multiword credential", content)
                self.assertNotIn("synthetic other credential", content)
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["metadata"]["arguments"][1], "[redacted]")


if __name__ == "__main__":
    unittest.main()
