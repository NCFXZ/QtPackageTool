# SPDX-License-Identifier: GPL-3.0-or-later

"""Bounded, optional Qt startup observation using the shared Windows Job runner."""

import os
import re
from pathlib import Path

from deployment.tools import run_tool


def controlled_environment(executable: Path) -> dict[str, str]:
    environment = {key: value for key, value in os.environ.items()
                   if not key.upper().startswith(("QT_", "QML", "QMAKE", "QTWEBENGINE", "QTQUICK", "QSG_"))
                   and key.upper() not in ("PATH", "QTDIR", "CMAKE_PREFIX_PATH")}
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    environment["PATH"] = os.pathsep.join(str(path) for path in (executable.parent, windows / "System32", windows))
    environment["QT_DEBUG_PLUGINS"] = "1"
    environment["QT_LOGGING_RULES"] = "qt.qpa.*=true;qt.qml.*=true"
    return environment


def run_smoke(executable: Path, *, arguments=(), timeout: float = 10, cancel_check=None,
              working_directory: Path | None = None, environment: dict | None = None) -> dict:
    """Observe startup; surviving the interval is not a portability verdict."""
    if not 0 < float(timeout) <= 3600:
        raise ValueError("Startup observation timeout must be between 0 and 3600 seconds.")
    executable = Path(executable).resolve(strict=True)
    result = run_tool(executable, arguments=arguments, timeout=timeout, cancel_check=cancel_check,
                      working_directory=working_directory,
                      environment=environment if environment is not None else controlled_environment(executable))
    result["limitations"] = ["This is a startup observation on the current machine, not clean-machine isolation or a complete functional test."]
    if result["status"] == "timed_out":
        result["status"] = "running"
        result.pop("error", None)
    if re.search(r"could not (?:find|load) the qt platform plugin|no qt platform plugin could be initialized|QQmlApplicationEngine failed to load|module .+ is not installed", result["output"], re.I):
        result["status"] = "failed" if result["status"] != "cancelled" else "cancelled"
        result["error"] = "Qt startup diagnostics reported a platform plugin or QML loading failure."
    return result
