# Qt Package Tool - A PyQt6-based application
# Copyright (c) 2025 NCFXZ
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

import json
from collections.abc import Callable, Iterable
from pathlib import Path

import win32api
from deployment.pe import read_pe_imports
from deployment.qt_config import read_qt_paths
from build.paths import is_safe_reparse_info


def _is_reparse_link(path: Path) -> bool:
    info = path.lstat()
    return not is_safe_reparse_info(info)


def validate_startup_libraries(
    executable: Path,
    check_cancelled: Callable[[], None],
    plugins: Iterable[Path] = (),
    libraries: Iterable[Path] = (),
    *,
    package_root: Path | None = None,
) -> None:
    """Check load-time imports using the package and Windows system folders."""
    package = executable.parent.resolve()
    boundary = Path(package_root).resolve() if package_root is not None else package
    if not package.is_relative_to(boundary):
        raise ValueError("Executable directory is outside the package.")
    machine, imports = read_pe_imports(executable)
    windows = Path(win32api.GetWindowsDirectory())
    system = windows / "System32"
    if machine == 0x14C and (windows / "SysWOW64").is_dir():
        system = windows / "SysWOW64"
    elif machine != 0x14C and (windows / "Sysnative").is_dir():
        system = windows / "Sysnative"

    pending = [(executable, imports)]
    seen = {executable}
    for kind, binaries in (("QML plugin", plugins), ("Qt dependency", libraries)):
        for binary in binaries:
            check_cancelled()
            if _is_reparse_link(binary) or not binary.resolve().is_relative_to(boundary):
                raise ValueError(f"{kind} points outside the package: {binary}")
            if binary in seen:
                continue
            actual_machine, imports = read_pe_imports(binary)
            if actual_machine != machine:
                raise ValueError(f"{kind} {binary.name} has a different architecture from {executable.name}.")
            seen.add(binary)
            pending.append((binary, imports))
    missing = {}
    while pending:
        check_cancelled()
        binary, dependencies = pending.pop()
        for name in dependencies:
            check_cancelled()
            relative = Path(name)
            if relative.name != name or relative.anchor or ":" in name:
                raise ValueError(f"Invalid imported library name in {binary.name}: {name}")
            key = name.casefold()
            if key.startswith(("api-ms-win-", "ext-ms-win-")):
                continue
            local = package / name
            if local in seen:
                continue
            seen.add(local)
            if local.is_file():
                if not local.resolve().is_relative_to(boundary):
                    raise ValueError(f"Imported library points outside the package: {name}")
                actual_machine, local_imports = read_pe_imports(local)
                if actual_machine != machine:
                    raise ValueError(f"Imported library {name} has a different architecture from {executable.name}.")
                pending.append((local, local_imports))
            elif not (system / name).is_file() and not (windows / name).is_file():
                missing[key] = f"{name} (required by {binary.name})"

    if missing:
        details = ", ".join(missing[key] for key in sorted(missing))
        raise ValueError(f"Required DLLs missing from the package and Windows system folders: {details}")


def read_qml_modules(output: str) -> list[dict]:
    entries = json.loads(output)
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        raise ValueError("Unexpected output from qmlimportscanner.")
    return [entry for entry in entries if entry.get("type") == "module" and entry.get("name")]


def qml_runtime_dirs(package: Path, qt_major: int, *, package_root: Path | None = None) -> list[Path]:
    """Return application-local QML import paths in runtime search order."""
    executable_dir = package.resolve()
    boundary = Path(package_root).resolve() if package_root is not None else executable_dir
    if not executable_dir.is_relative_to(boundary):
        raise ValueError("Executable directory is outside the package.")
    prefix = executable_dir
    imports = ["imports" if qt_major <= 4 else "qml"]
    paths = read_qt_paths(executable_dir, qt_major)
    if paths:
        configured_prefix = paths.get("prefix", ".")
        if not isinstance(configured_prefix, str):
            raise ValueError("Qt runtime prefix must be a single path.")
        prefix /= configured_prefix
        legacy = paths.get("imports", "imports") if qt_major <= 4 else paths.get("qml2imports", "qml")
        value = paths.get("qmlimports", legacy) if qt_major >= 6 else legacy
        imports = value if isinstance(value, list) else [value]

    directories = dict.fromkeys([executable_dir, *((prefix / entry).resolve() for entry in imports)])
    return [path for path in directories if path.is_relative_to(boundary) and path.is_dir()]


def check_qml_modules(
    modules: list[dict],
    package: Path,
    debug: bool,
    check_cancelled: Callable[[], None],
) -> tuple[set[str], set[Path]]:
    package_root = package.resolve()
    missing = {module["name"] for module in modules if not module.get("path")}
    required = set()
    optional = set()
    plugins = set()
    for module in modules:
        check_cancelled()
        if not module.get("path"):
            continue
        module_path = Path(module["path"])
        try:
            if _is_reparse_link(module_path):
                missing.add(module["name"])
                continue
            resolved_module = module_path.resolve(strict=True)
        except OSError:
            missing.add(module["name"])
            continue
        if not resolved_module.is_relative_to(package_root):
            missing.add(module["name"])
            continue
        qmldir = resolved_module / "qmldir"
        if not qmldir.is_file():
            continue
        try:
            if _is_reparse_link(qmldir) or not qmldir.resolve(strict=True).is_relative_to(package_root):
                missing.add(module["name"])
                continue
        except OSError:
            missing.add(module["name"])
            continue
        for line in qmldir.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            match line.partition("#")[0].split():
                case ["optional", "import", name, *_]:
                    optional.add(name)
                case ["default", "import", name, *_] | ["import" | "depends", name, *_]:
                    required.add(name)
                case ["plugin", name, *location]:
                    directory = qmldir.parent / (location[0] if location else ".")
                    names = [f"{name}d.dll", f"{name}.dll"] if debug else [f"{name}.dll"]
                    for filename in names:
                        candidate = directory / filename
                        if not candidate.is_file():
                            continue
                        try:
                            if _is_reparse_link(candidate):
                                continue
                            plugin = candidate.resolve(strict=True)
                        except OSError:
                            continue
                        if plugin.is_relative_to(package_root) and plugin.is_file():
                            plugins.add(plugin)
                            break
                    else:
                        raise ValueError(f"Required QML plugin {name} is missing for {module['name']}.")

    optional_missing = missing & (optional - required)
    if missing_required := missing - optional_missing:
        raise ValueError(f"Required QML modules are unavailable: {', '.join(sorted(missing_required))}")
    return optional_missing, plugins
