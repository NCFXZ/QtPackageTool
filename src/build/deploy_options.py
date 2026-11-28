# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional windeployqt switches gated by the selected tool's own help."""

import re
from pathlib import Path
from deployment.tools import run_tool


def deployment_arguments(qt_bin: Path, options, *, cancel_check=None) -> list[str]:
    flags = []
    for field, flag in (("no_translations", "--no-translations"), ("no_opengl_sw", "--no-opengl-sw"),
                        ("no_system_d3d_compiler", "--no-system-d3d-compiler")):
        if getattr(options, field):
            flags.append(flag)
    if options.translation_languages:
        flags.extend(("--translations", ",".join(options.translation_languages)))
    if not flags:
        return []
    result = run_tool(qt_bin / "windeployqt.exe", arguments=("--help",), timeout=10, cancel_check=cancel_check)
    supported = set(re.findall(r"(?<!\w)--[a-z][a-z0-9-]*", result["output"]))
    missing = [flag for flag in flags if flag.startswith("--") and flag not in supported]
    if result["status"] != "exited" or result["exit_code"] != 0 or missing:
        raise ValueError("The selected deployment tool does not support the requested options: " + ", ".join(missing or flags))
    return flags
