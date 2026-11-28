# SPDX-License-Identifier: GPL-3.0-or-later

"""CLI input boundaries, cancellation and structured result contracts."""

import contextlib
import io
import json
import signal
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app import cli


class CliContractTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.base_job = {"project": "project/CMakeLists.txt", "qt": "qt/bin", "output": "output"}

    def invoke(self, arguments, *, signal_handler=None):
        output, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error), patch.object(cli.signal, "signal", side_effect=signal_handler or (lambda *_: signal.default_int_handler)):
            code = cli.main(arguments)
        return code, output.getvalue(), error.getvalue()

    def test_malformed_path_options_are_value_errors_not_type_errors(self):
        for key in ("toolchain_file", "qml_source", "smoke_working_directory"):
            for invalid in (42, ["path"], {"path": "x"}):
                with self.subTest(key=key, invalid=invalid), self.assertRaises(ValueError):
                    cli.expand_batch({"jobs": [{**self.base_job, "options": {key: invalid}}]}, self.root)
        for options in ({"targets": "app"}, {"dependency_paths": [42]}, {"smoke_timeout": "ten"}, {"unknown": True}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                cli.expand_batch({"jobs": [{**self.base_job, "options": options}]}, self.root)

    def test_batch_paths_and_external_resources_resolve_against_job_file(self):
        jobs = cli.expand_batch({"defaults": {"options": {"dependency_paths": ["third party/bin"]}}, "jobs": [{
            **self.base_job,
            "external": [{"Source": "resources/config.json", "Destination": "/config.json", "Type": "Copy Only"}],
            "options": {"toolchain_file": "toolchains/custom.cmake"},
            "matrix": {"configuration": ["Release", "Debug"]},
        }]}, self.root)
        self.assertEqual(len(jobs), 2)
        for job in jobs:
            self.assertEqual(job["external"][0]["Source"], str(self.root / "resources/config.json"))
            self.assertEqual(job["external"][0]["Destination"], "/config.json")
            self.assertEqual(job["options"]["toolchain_file"], str(self.root / "toolchains/custom.cmake"))
            self.assertEqual(job["options"]["dependency_paths"], [str(self.root / "third party/bin")])

    def test_batch_rejects_invalid_external_resource_types(self):
        for invalid in ({}, "config", [42], [{"Source": 42, "Destination": "/config"}], [{"Source": "config", "Destination": 1}]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                cli.expand_batch({"jobs": [{**self.base_job, "external": invalid}]}, self.root)

    def test_invalid_options_return_structured_failure_without_running_a_job(self):
        with patch.object(cli, "run_job") as run:
            code, output, error = self.invoke(["build", "app.pro", "--qt", "qt", "--output", "out", "--smoke-timeout", "nan"])
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertFalse(json.loads(error)["ok"])
        run.assert_not_called()

    def test_non_windows_automatic_discovery_is_a_clear_json_error(self):
        with patch.object(cli.os, "name", "posix"):
            code, output, error = self.invoke(["kits"])
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("inspect-kit", json.loads(error)["error"])

    def test_platform_target_listing_returns_targets_with_configured_status(self):
        package = self.root / "configured"
        package.mkdir()
        (package / "available-targets.json").write_text(json.dumps({"viewer": ["libviewer.so"], "helper": ["libhelper.so"]}), encoding="utf-8")
        with patch("build.platforms.run_platform_job", return_value=package):
            result = cli.run_job({**{key: str(self.root / value) for key, value in self.base_job.items()},
                                  "options": {"backend": "android", "list_targets": True}})
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "configured")
        self.assertEqual(set(result["targets"]), {"viewer", "helper"})

    def test_artifact_ctrl_c_reaches_packager_and_returns_130(self):
        callbacks = []
        def install(_, handler):
            callbacks.append(handler)
            return signal.default_int_handler
        def create(*args, cancel_check=None, **kwargs):
            self.assertTrue(callable(cancel_check))
            callbacks[0](signal.SIGINT, None)
            cancel_check()
            self.fail("Cancelled artifact creation must not continue")
        with patch("deployment.artifacts.create_artifact", side_effect=create):
            code, _, error = self.invoke(["artifact", str(self.root), "--format", "zip"], signal_handler=install)
        self.assertEqual(code, 130)
        self.assertIn("cancelled", json.loads(error)["error"].casefold())
        self.assertIs(callbacks[-1], signal.default_int_handler)

    def test_batch_json_report_redacts_option_secrets(self):
        source, report = self.root / "jobs.json", self.root / "report.json"
        source.write_text(json.dumps({"jobs": [{**self.base_job, "options": {"cmake_arguments": ["-DAPI_KEY=private-secret"]}}]}), encoding="utf-8")
        with patch.object(cli, "run_job", return_value={"ok": True, "path": "package"}):
            code, output, _ = self.invoke(["batch", str(source), "--report", str(report)])
        self.assertEqual(code, 0)
        self.assertNotIn("private-secret", output)
        self.assertNotIn("private-secret", report.read_text(encoding="utf-8"))
        self.assertIn("[redacted]", output)


if __name__ == "__main__":
    unittest.main()
