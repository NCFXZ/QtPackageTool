# SPDX-License-Identifier: GPL-3.0-or-later

"""Run a selected Windows tool with bounded output and owned process cleanup."""

import math
import os
import time
from collections import deque
from pathlib import Path


_application = None


def run_tool(executable: Path, *, arguments=(), timeout: float = 0, cancel_check=None,
             working_directory: Path | None = None, environment: dict | None = None,
             output_callback=None, output_limit: int = 1024 * 1024, encoding="utf-8", cmdline: str | None = None) -> dict:
    """Wait for completion, cancellation or a deadline; zero timeout is unlimited."""
    from PyQt6.QtCore import QCoreApplication, QEventLoop, QObject, QTimer
    from build.process import BuildProcess

    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 <= timeout <= 604800:
        raise ValueError("Tool timeout must be between 0 and 604800 seconds.")
    if not isinstance(output_limit, int) or not 1 <= output_limit <= 16 * 1024 * 1024:
        raise ValueError("Tool output limit must be between 1 and 16777216 characters.")
    executable = Path(executable).resolve(strict=True)
    if not executable.is_file():
        raise FileNotFoundError(executable)
    arguments = [str(value) for value in arguments]
    if any("\0" in value for value in arguments):
        raise ValueError("Tool arguments contain a NUL character.")
    global _application
    app = QCoreApplication.instance()
    if app is None:
        _application = app = QCoreApplication([])
    owner = QObject()
    process = BuildProcess(owner)
    loop = QEventLoop()
    timer = QTimer(owner)
    timer.setInterval(25)
    output, size = deque(), 0
    result = {"status": "failed", "exit_code": None, "output": "", "duration": 0}
    ending, requested_at = None, None
    started = time.monotonic()

    def receive(text, stderr):
        nonlocal size, ending, requested_at
        if output_callback:
            try:
                output_callback(text, stderr)
            except BaseException as exc:
                if ending is None:
                    ending, requested_at = "failed", time.monotonic()
                    result["error"] = f"Tool output could not be handled: {exc}"
                    process.terminate()
        output.append(text)
        size += len(text)
        while output and size > output_limit:
            excess = size - output_limit
            if len(output[0]) <= excess:
                size -= len(output.popleft())
            else:
                output[0] = output[0][excess:]
                size -= excess

    def finish(code):
        result.update(exit_code=code, status=ending or ("exited" if code == 0 else "failed"))
        loop.quit()

    def failed(message):
        result.update(error=message, status=ending or "failed")
        loop.quit()

    def poll():
        nonlocal ending, requested_at
        if ending is None:
            try:
                if cancel_check:
                    cancel_check()
            except BaseException as exc:
                ending = "cancelled"
                result["error"] = str(exc)
            if ending is None and timeout and time.monotonic() - started >= timeout:
                ending = "timed_out"
                result["error"] = f"Tool execution timed out after {timeout:g} seconds."
            if ending:
                requested_at = time.monotonic()
                process.terminate()
        elif process.running and time.monotonic() - requested_at > 5:
            process._complete(error="Tool execution could not confirm process termination.")

    process.output.connect(receive)
    process.finished.connect(finish)
    process.failed.connect(failed)
    timer.timeout.connect(poll)
    try:
        if cancel_check:
            cancel_check()
        kwargs = {"encoding": encoding}
        if cmdline is not None:
            if not isinstance(cmdline, str) or "\0" in cmdline:
                raise ValueError("Tool command line must be a string without NUL characters.")
            kwargs["cmdline"] = cmdline
        process.start(executable, arguments, str(working_directory or executable.parent),
                      dict(environment) if environment is not None else dict(os.environ), **kwargs)
        timer.start()
        loop.exec()
    except BaseException:
        if process.running:
            process._complete(error="Tool execution interrupted.")
        raise
    finally:
        timer.stop()
        if process.running:
            process._complete(error="Tool execution ended before process exit.")
        owner.deleteLater()
    result["duration"] = round(time.monotonic() - started, 3)
    result["output"] = "".join(output)
    return result
