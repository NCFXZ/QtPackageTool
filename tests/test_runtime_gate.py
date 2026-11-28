# SPDX-License-Identifier: GPL-3.0-or-later

"""Real Windows session presence and updater exclusion for GUI/CLI entry points."""

import contextlib
import io
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading
import unittest
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app import cli, runtime_gate

if sys.platform == "win32":
    import pywintypes
    import win32event


@unittest.skipUnless(sys.platform == "win32", "Windows named mutex integration")
class RuntimeGateTests(unittest.TestCase):
    def setUp(self):
        # Never open, own, or replace the production application's mutex names.
        prefix = "Local\\QtPackageTool.Test." + uuid.uuid4().hex
        self.application_name = prefix + ".Application"
        self.update_name = prefix + ".UpdateWorker"
        self.names = patch.multiple(runtime_gate, APPLICATION_MUTEX=self.application_name, UPDATE_MUTEX=self.update_name)
        self.names.start()
        self.addCleanup(self.names.stop)

    def assert_present(self, name):
        handle = win32event.OpenMutex(0x00100000, False, name)
        handle.Close()

    def assert_absent(self, name):
        try:
            handle = win32event.OpenMutex(0x00100000, False, name)
        except pywintypes.error as exc:
            self.assertEqual(exc.winerror, 2)
        else:
            handle.Close()
            self.fail(f"The owned test mutex is still present: {name}")

    def invoke(self, callback):
        output, error = io.StringIO(), io.StringIO()
        with patch.object(cli, "_main", callback), contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            result = cli.main(["unused-test-command"])
        return result, output.getvalue(), error.getvalue()

    def test_context_is_visible_throughout_and_releases_on_normal_exit(self):
        self.assert_absent(self.application_name)
        with runtime_gate.application_guard() as allowed:
            self.assertTrue(allowed)
            self.assert_present(self.application_name)
            # Presence does not impose a single-instance restriction: every
            # concurrent session retains its own handle until it finishes.
            with runtime_gate.application_guard() as second_allowed:
                self.assertTrue(second_allowed)
                self.assert_present(self.application_name)
            self.assert_present(self.application_name)
        self.assert_absent(self.application_name)

    def test_exception_path_releases_the_application_presence_handle(self):
        with self.assertRaisesRegex(ValueError, "callback failure"):
            with runtime_gate.application_guard() as allowed:
                self.assertTrue(allowed)
                self.assert_present(self.application_name)
                raise ValueError("callback failure")
        self.assert_absent(self.application_name)

    def test_existing_worker_refuses_entry_and_cli_does_not_dispatch(self):
        worker = win32event.CreateMutex(None, False, self.update_name)
        try:
            with runtime_gate.application_guard() as allowed:
                self.assertFalse(allowed)
                self.assert_present(self.application_name)
            self.assert_absent(self.application_name)
            with patch.object(cli, "_main") as callback:
                code, output, error = self.invoke(callback)
                callback.assert_not_called()
            self.assertEqual(code, 1)
            self.assertEqual(output, "")
            result = json.loads(error)
            self.assertFalse(result["ok"])
            self.assertIn("update", result["error"])
            self.assert_absent(self.application_name)
        finally:
            worker.Close()
        self.assert_absent(self.update_name)

    def test_cli_callback_holds_presence_until_return_and_after_errors(self):
        def callback(arguments):
            self.assert_present(self.application_name)
            return 7
        self.assertEqual(self.invoke(callback), (7, "", ""))
        self.assert_absent(self.application_name)
        def failing(arguments):
            self.assert_present(self.application_name)
            raise RuntimeError("callback failed")
        code, output, error = self.invoke(failing)
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("callback failed", json.loads(error)["error"])
        self.assert_absent(self.application_name)

    def test_cannot_check_worker_is_fail_closed_and_releases_presence(self):
        denied = pywintypes.error(5, "OpenMutex", "Access denied")
        with patch.object(win32event, "OpenMutex", side_effect=denied), patch.object(cli, "_main") as callback:
            code, output, error = self.invoke(callback)
            callback.assert_not_called()
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("Could not check", json.loads(error)["error"])
        self.assert_absent(self.application_name)

    def test_live_cli_is_observable_and_worker_blocks_a_new_cli_process(self):
        script = (
            "import sys\n"
            f"sys.path.insert(0, {str(ROOT / 'src')!r})\n"
            "from app import cli,runtime_gate\n"
            "runtime_gate.APPLICATION_MUTEX=sys.argv[1]\n"
            "runtime_gate.UPDATE_MUTEX=sys.argv[2]\n"
            "def callback(arguments):\n"
            " print('callback-ready',flush=True)\n"
            " sys.stdin.read(1)\n"
            " print('callback-finished',flush=True)\n"
            " return 0\n"
            "cli._main=callback\n"
            "raise SystemExit(cli.main(['test-command']))\n"
        )
        command = [sys.executable, "-I", "-B", "-u", "-c", script, self.application_name, self.update_name]
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        worker = None
        first_line = queue.Queue()
        reader = threading.Thread(target=lambda: first_line.put(process.stdout.readline()), daemon=True)
        reader.start()
        try:
            self.assertEqual(first_line.get(timeout=10).strip(), "callback-ready")
            reader.join(timeout=1)
            self.assertIsNone(process.poll())
            self.assert_present(self.application_name)
            # An updater starting now can observe the older CLI's presence.
            # The older job keeps running; a new CLI must refuse to dispatch.
            worker = win32event.CreateMutex(None, False, self.update_name)
            blocked = subprocess.run(command, input="", capture_output=True, text=True, timeout=10,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(blocked.returncode, 1)
            self.assertEqual(blocked.stdout, "")
            self.assertFalse(json.loads(blocked.stderr)["ok"])
            self.assertIsNone(process.poll())
            self.assert_present(self.application_name)
            worker.Close()
            worker = None
            output, error = process.communicate(input="x", timeout=10)
            self.assertEqual(process.returncode, 0, error)
            self.assertIn("callback-finished", output)
            self.assert_absent(self.application_name)
        finally:
            if worker is not None:
                worker.Close()
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=10)
            reader.join(timeout=1)


class NativeHostGateTests(unittest.TestCase):
    def test_non_windows_guard_needs_no_windows_services(self):
        with patch.object(runtime_gate.os, "name", "posix"):
            with runtime_gate.application_guard() as allowed:
                self.assertTrue(allowed)


if __name__ == "__main__":
    unittest.main()
