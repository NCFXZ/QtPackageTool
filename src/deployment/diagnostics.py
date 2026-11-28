# SPDX-License-Identifier: GPL-3.0-or-later

"""Explicit dependency resolution and checks for runtime-loaded Qt components."""

import hashlib
import os
import re
import shutil
from collections.abc import Iterable
from pathlib import Path

from build.paths import entry_status
from deployment.pe import read_pe_dependencies
from deployment.qt_config import read_qt_paths, runtime_path


def _files(root: Path, cancel_check=None) -> list[Path]:
    root = root.absolute()
    entry_status(root)
    result = []
    for parent, directories, names in os.walk(root, followlinks=False):
        if cancel_check:
            cancel_check()
        for name in directories:
            entry_status(Path(parent) / name)
        for name in sorted(names):
            path = Path(parent) / name
            entry_status(path)
            result.append(path)
            if len(result) > 100000:
                raise ValueError(f"Dependency directory contains too many files: {root}")
    return result


def _digest(path: Path, cancel_check=None) -> str:
    digest = hashlib.sha256()
    if cancel_check:
        cancel_check()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            if cancel_check:
                cancel_check()
            digest.update(block)
    return digest.hexdigest()


def _system_library(name: str, machine: int) -> bool:
    if name.casefold().startswith(("api-ms-win-", "ext-ms-win-")):
        return True
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    system = windows / ("SysWOW64" if machine == 0x14C and (windows / "SysWOW64").is_dir() else "System32")
    if machine != 0x14C and (windows / "Sysnative").is_dir():
        system = windows / "Sysnative"
    return (system / name).is_file() or (windows / name).is_file()


def resolve_third_party(
    package: Path, search_paths: Iterable[Path], *, qt_bin: Path | None = None, cancel_check=None,
    runtime_directory: Path | None = None,
    required_binaries: Iterable[Path] = (),
) -> list[dict]:
    """Copy missing DLLs only from user-selected roots or the selected Qt's bin.

    Missing delay imports are reported as warnings: absence does not establish
    that the application needs that optional code path. No system DLL is copied.
    """
    package = package.resolve(strict=True)
    runtime = Path(runtime_directory).resolve(strict=True) if runtime_directory is not None else package
    if not runtime.is_dir() or not runtime.is_relative_to(package):
        raise ValueError("Runtime directory is outside the package.")
    binaries = [path for path in _files(package, cancel_check) if path.suffix.casefold() in (".exe", ".dll")]
    required = {Path(path).resolve(strict=True) for path in required_binaries}
    if any(not path.is_relative_to(package) for path in required):
        raise ValueError("A required dependency binary is outside the package.")
    # A copied Qt plugin is not proof that the application uses it. Start with
    # executable entry points, the default Windows platform plugin, and plugins
    # confirmed by QML scanning or explicit selection. Requiredness propagates
    # through ordinary imports, and an optional node can be revisited as required.
    pending = [(path, read_pe_dependencies(path), path.suffix.casefold() == ".exe"
                or bool(re.fullmatch(r"qwindowsd?\.dll", path.name, re.I)) or path in required)
               for path in binaries]
    candidates = {}
    roots = dict.fromkeys(Path(path).absolute() for path in search_paths)
    if qt_bin is not None:
        roots[Path(qt_bin).absolute()] = None
    for root in roots:
        if not root.is_dir():
            raise FileNotFoundError(f"Dependency search directory not found: {root}")
        for path in _files(root, cancel_check):
            if path.suffix.casefold() == ".dll":
                candidates.setdefault(path.name.casefold(), []).append(path)
    diagnostics, visited, missing_issues = [], {}, {}
    while pending:
        if cancel_check:
            cancel_check()
        binary, dependencies, is_required = pending.pop()
        if binary in visited and (visited[binary] or not is_required):
            continue
        visited[binary] = is_required
        for delayed, names in ((False, dependencies.imports), (True, dependencies.delay_imports)):
            for name in names:
                if cancel_check:
                    cancel_check()
                if Path(name).name != name or any(char in name for char in "/\\:\0"):
                    raise ValueError(f"Invalid dependency name in {binary.name}: {name}")
                # Qt's Windows loader uses LoadLibrary: a plugin's own folder
                # is not an implicit DLL search directory for its imports.
                local = runtime / name if (runtime / name).is_file() else None
                compiler_runtime = bool(re.fullmatch(r"(?:vcruntime|msvcp|msvcr|concrt|vcomp)\d+(?:_\d+)?d?\.dll|ucrtbased\.dll", name, re.I))
                if compiler_runtime:
                    debug_runtime = name.casefold().endswith("d.dll")
                    diagnostics.append({"severity": "warning" if debug_runtime or not local else "info",
                                        "code": "compiler-runtime", "library": name,
                                        "provision": "package" if local else "target-system",
                                        "host_available": _system_library(name, dependencies.machine),
                                        "required_by": str(binary.relative_to(package)), "delayed": delayed,
                                        "message": (f"{name}: Debug compiler runtime is intended for development; it was not collected from developer search directories."
                                                    if debug_runtime else
                                                    f"{name}: provided by the package." if local else
                                                    f"{name}: the target system needs the matching official compiler runtime, even when it is installed on this build machine.")})
                if local:
                    entry_status(local)
                    imported = read_pe_dependencies(local)
                    if imported.machine != dependencies.machine:
                        raise ValueError(f"Dependency architecture mismatch: {name} required by {binary.name}")
                    pending.append((local, imported, is_required and not delayed))
                    continue
                if compiler_runtime:
                    continue
                if _system_library(name, dependencies.machine):
                    continue
                matches = list(dict.fromkeys(candidates.get(name.casefold(), [])))
                sibling = binary.parent / name
                if sibling.is_file() and sibling not in matches:
                    entry_status(sibling)
                    matches.insert(0, sibling)
                if not matches:
                    key = (binary, name.casefold(), delayed)
                    hard_required = is_required and not delayed
                    issue = {"severity": "error" if hard_required else "warning", "code": "missing-dll",
                             "library": name, "delayed": delayed, "required": hard_required,
                             "required_by": str(binary.relative_to(package)),
                             "message": f"{name} was not found in the package, Windows, or explicit search paths."
                             + ("" if hard_required else f" {binary.name} is optional in this check; using that plugin or delayed code path requires this additional dependency.")}
                    if key in missing_issues:
                        missing_issues[key].update(issue)
                    else:
                        diagnostics.append(issue)
                        missing_issues[key] = issue
                    continue
                hashes = {_digest(path, cancel_check) for path in matches}
                if len(hashes) != 1:
                    raise ValueError(f"Conflicting DLLs in dependency search paths: {name}")
                source = matches[0]
                imported = read_pe_dependencies(source)
                if imported.machine != dependencies.machine:
                    raise ValueError(f"Dependency architecture mismatch: {source} required by {binary.name}")
                destination = runtime / name
                # Exclusive creation prevents replacing files supplied by the project.
                target = destination.open("xb")
                try:
                    with target, source.open("rb") as origin:
                        while block := origin.read(1024 * 1024):
                            if cancel_check:
                                cancel_check()
                            target.write(block)
                    shutil.copystat(source, destination)
                except BaseException:
                    destination.unlink(missing_ok=True)
                    raise
                diagnostics.append({"severity": "info", "code": "copied-dll", "library": name,
                                    "source": str(source), "destination": destination.relative_to(package).as_posix(), "sha256": next(iter(hashes)),
                                    "delayed": delayed, "message": f"Collected {name} from an explicit dependency directory."})
                pending.append((destination, imported, is_required and not delayed))
    return diagnostics


def check_special_modules(package: Path, qt_bin: Path, *, configuration: str = "Release",
                          package_root: Path | None = None) -> list[dict]:
    """Validate only modules actually present in the package, using the kit as baseline."""
    package = package.resolve(strict=True)
    boundary = Path(package_root).resolve(strict=True) if package_root is not None else package
    if not package.is_relative_to(boundary):
        raise ValueError("Executable directory is outside the package.")
    files = _files(boundary)
    names = {path.name.casefold() for path in files}
    result = []
    if any(re.match(r"qt[56]webengine(?:core|widgets)d?\.dll$", name) for name in names):
        major = "6" if any(name.startswith("qt6webengine") for name in names) else "5"
        # Debug applications may legitimately use a release-only Qt kit. The
        # deployed WebEngine DLL, rather than the requested application mode,
        # determines the helper and snapshot that must accompany it.
        debug = any(re.fullmatch(r"qt[56]webengine(?:core|widgets)d\.dll", name) for name in names)
        try:
            paths = read_qt_paths(package, int(major))
        except (OSError, ValueError) as exc:
            paths = {}
            result.append({"severity": "error", "code": "qt-config", "message": str(exc)})
        def runtime_directory(key, default):
            try:
                return runtime_path(package, boundary, paths, key, default)
            except ValueError as exc:
                result.append({"severity": "error", "code": "qt-config", "message": str(exc)})
                return package / ".invalid-qt-runtime-path"
        helpers = runtime_directory("libraryexecutables", ".")
        data = runtime_directory("data", ".")
        translations = runtime_directory("translations", "translations")
        helper = "qtwebengineprocessd.exe" if debug else "qtwebengineprocess.exe"
        if not (helpers / helper).is_file():
            result.append({"severity": "error", "code": "webengine-process", "message": f"Qt WebEngine helper is missing: {helper}"})
        baseline = []
        for root in (qt_bin.parent / "resources", qt_bin):
            if root.is_dir():
                baseline.extend(path for path in root.iterdir() if path.is_file() and
                                (path.name.startswith("qtwebengine_resources") and path.suffix == ".pak"
                                 or path.name == "icudtl.dat"
                                 or path.name.startswith("v8_context_snapshot") and
                                 (path.name.endswith(".debug.bin") if debug else not path.name.endswith(".debug.bin"))))
        if not baseline:
            result.append({"severity": "warning", "code": "webengine-baseline", "message": "No WebEngine resource baseline was available in the selected Qt kit; resource completeness is unverified."})
        for path in baseline:
            if not any((root / path.name).is_file() for root in (data / "resources", data, package)):
                result.append({"severity": "error", "code": "webengine-resource", "message": f"Qt WebEngine resource is missing: {path.name}"})
        locales = list((translations / "qtwebengine_locales").glob("*.pak"))
        if not locales:
            result.append({"severity": "error", "code": "webengine-locales", "message": "Qt WebEngine locale data is missing."})
    for folder, code in (("sqldrivers", "sql"), ("tls", "tls"), ("multimedia", "multimedia"), ("imageformats", "imageformats")):
        plugins = [str(path.relative_to(boundary)) for path in files if path.suffix.casefold() == ".dll" and
                   any(part.casefold() == folder for part in path.parts)]
        if plugins:
            result.append({"severity": "info", "code": code, "message": f"Collected {len(plugins)} {folder} plugins; runtime feature use still requires application testing.", "files": plugins})
    result.append({"severity": "info", "code": "dynamic-loading", "message": "Arbitrary runtime-loaded libraries and hardware-dependent functionality require application-specific tests or explicit dependency rules."})
    return result
