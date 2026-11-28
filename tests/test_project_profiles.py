# SPDX-License-Identifier: GPL-3.0-or-later

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app.profiles import ProfileStore, cli_command, export_batch, export_session, load_profile
from app.cli import expand_batch
from app import cli
from build.arguments import split_arguments
from unittest.mock import patch
import contextlib
import io


class ProjectProfileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.session = {"project": str(self.root / "project" / "app.pro"), "kit": str(self.root / "Qt" / "bin"),
                        "output": str(self.root / "output"), "clean": True,
                        "external": [[str(self.root / "data" / "test.json"), "/test.json"]],
                        "options": {"smoke_timeout": 0.25, "cmake_arguments": ["-DAPI_KEY=export-secret"]}}

    def test_named_profiles_keep_separate_options_and_delete_only_selected_name(self):
        store = ProfileStore(self.root / "profiles.json")
        store.save("First", self.session)
        store.save("Second", {**self.session, "options": {"configuration": "Debug"}})
        self.assertEqual(store.names(), ["First", "Second"])
        self.assertEqual(store.get("First")["options"]["smoke_timeout"], 0.25)
        self.assertEqual(store.get("Second")["options"]["configuration"], "Debug")
        self.assertNotIn("export-secret", store.path.read_text(encoding="utf-8"))
        store.delete("First")
        self.assertEqual(store.names(), ["Second"])

    def test_profile_export_is_portable_redacted_and_does_not_overwrite(self):
        path = self.root / "export.json"
        export_session(self.session, path, name="Portable")
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("export-secret", text)
        self.assertEqual(json.loads(text)["session"]["project"], str(Path("project") / "app.pro"))
        name, session = load_profile(path)
        self.assertEqual(name, "Portable")
        self.assertEqual(session["project"], self.session["project"])
        self.assertEqual(session["external"], self.session["external"])
        with self.assertRaises(FileExistsError):
            export_session(self.session, path)

    def test_exported_batch_round_trips_external_paths_and_options(self):
        path = self.root / "jobs.json"
        export_batch(self.session, path)
        jobs = expand_batch(json.loads(path.read_text(encoding="utf-8")), path.parent)
        self.assertEqual(jobs[0]["project"], self.session["project"])
        self.assertEqual(jobs[0]["external"][0]["Source"], self.session["external"][0][0])
        self.assertEqual(jobs[0]["options"]["smoke_timeout"], 0.25)
        self.assertFalse(jobs[0]["keep_build"])
        command = cli_command(self.session)
        self.assertNotIn("export-secret", command)
        self.assertIn("--resource=", command)

    def test_invalid_or_oversized_profiles_are_rejected(self):
        path = self.root / "bad.json"
        path.write_text('{"schema":99}', encoding="utf-8")
        with self.assertRaises(ValueError):
            load_profile(path)
        path.write_text("x" * (1024 * 1024 + 1), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "1 MiB"):
            load_profile(path)
        store = ProfileStore(self.root / "store.json")
        with self.assertRaises(ValueError):
            store.save("Bad\nName", self.session)

    def test_exported_cli_command_round_trips_extended_options_and_resource_json(self):
        self.session["options"] = {"configuration": "Debug", "stage_timeout": 12.5, "total_timeout": 100,
            "translation_languages": ["zh_CN", "en"], "exclude_patterns": ["*.lib"], "archive_symbols": True,
            "publisher": "Example Publisher", "installer_languages": ["english", "german"],
            "installer_app_id": "7da963e5-e6c7-4f86-a603-3868933b2c90", "package_name": "My App", "package_version": "2.0",
            "sign_thumbprint": "ab" * 20, "smoke_arguments": ["", "C:\\trailing folder\\", 'quoted "value"']}
        arguments = split_arguments(cli_command(self.session))[1:]
        with patch.object(cli, "run_job", return_value={"ok": True}) as run, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli._main(arguments), 0)
        job = run.call_args.args[0]
        for key, expected in self.session["options"].items():
            self.assertEqual(job["options"][key], expected)
        self.assertEqual(job["external"][0]["Source"], self.session["external"][0][0])

    def test_cli_explicit_clang_executable_does_not_select_msvc_in_same_directory(self):
        from toolchains.models import Toolchain, MSVC, CLANG_CL
        shared = self.root / "VC" / "Auxiliary" / "Build"
        executable = self.root / "LLVM" / "bin" / "clang-cl.exe"
        executable.parent.mkdir(parents=True)
        executable.touch()
        kit = Toolchain(self.root / "Qt", "x86_64", kind=MSVC, msvc="19.30")
        msvc = Toolchain(shared, "x86_64", kind=MSVC, msvc="19.40")
        clang = Toolchain(shared, "x86_64", kind=CLANG_CL, msvc="19.40", executable=str(executable))
        with patch("toolchains.discovery.qt_toolchain", return_value=kit), patch("toolchains.discovery.discover_toolchains", return_value=({}, [msvc, clang])):
            self.assertIs(cli._compiler(kit.directory, str(executable)), clang)


if __name__ == "__main__":
    unittest.main()
