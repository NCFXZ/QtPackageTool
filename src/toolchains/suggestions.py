# SPDX-License-Identifier: GPL-3.0-or-later

"""Bounded, passive suggestions from project package-manager configuration."""

import re
from itertools import islice
from pathlib import Path

from build.paths import entry_status


def dependency_suggestions(project: Path, build_dir: Path | None = None) -> list[str]:
    """Return existing DLL folders for user confirmation, without copying files."""
    project = Path(project)
    root = project if project.is_dir() else project.parent
    build = Path(build_dir) if build_dir else root / "build"
    roots, total = [], 0
    def add(value: str, parent: Path):
        if not value or "$" in value or "\0" in value or len(roots) >= 256:
            return
        for part in islice(value.split(";"), 256 - len(roots)):
            path = Path(part)
            path = path if path.is_absolute() else parent / path
            if not path.drive.startswith("\\\\"):
                roots.append(path)
    for cache in (root / "CMakeCache.txt", build / "CMakeCache.txt"):
        try:
            entry_status(cache)
            with cache.open("rb") as stream:
                data = stream.read(1024 * 1024 + 1)
            if len(data) > 1024 * 1024:
                continue
            for name, value in re.findall(r"(?m)^([A-Za-z_][\w]*)(?::[^=\r\n]+)?=([^\r\n]*)", data.decode("utf-8-sig", errors="replace")):
                if name in ("VCPKG_INSTALLED_DIR", "CMAKE_PREFIX_PATH") or "CONAN" in name and ("BIN_DIR" in name or "RUNTIME_LIB_DIR" in name):
                    add(value, cache.parent)
        except OSError:
            pass
    roots.extend((root / "vcpkg_installed", build / "vcpkg_installed"))
    # CMakeDeps writes concrete *_BIN_DIRS_* into small generated data files.
    def data_files():
        pending, visited, files = [(build, 0)], 0, 0
        while pending and visited < 128 and files < 64:
            directory, depth = pending.pop()
            visited += 1
            try:
                entry_status(directory)
                for item in islice(directory.iterdir(), 256):
                    entry_status(item)
                    if item.is_dir() and depth < 3:
                        pending.append((item, depth + 1))
                    elif item.name.endswith("data.cmake") and item.is_file():
                        files += 1
                        yield item
                        if files >= 64:
                            return
            except (OSError, ValueError):
                continue
    files = data_files()
    for path in files:
        try:
            entry_status(path)
            with path.open("rb") as stream:
                data = stream.read(1024 * 1024 + 1)
            total += len(data)
            if len(data) > 1024 * 1024 or total > 4 * 1024 * 1024:
                break
            for value in re.findall(r"set\(\w*(?:BIN_DIRS|RUNTIME_LIB_DIRS)\w*\s+([^\n)]*)\)", data.decode("utf-8-sig", errors="replace"), re.I):
                for item in re.findall(r'"([^"]+)"|([^\s"]+)', value):
                    add(item[0] or item[1], path.parent)
        except (OSError, ValueError):
            continue
    candidates = []
    for directory in roots:
        candidates.extend((directory, directory / "bin", directory / "debug/bin"))
        if directory.name.casefold() == "vcpkg_installed" and directory.is_dir():
            try:
                candidates.extend(child / suffix for child in islice(directory.iterdir(), 64) for suffix in ("bin", "debug/bin"))
            except OSError:
                pass
    found = set()
    for directory in candidates:
        if len(found) >= 64:
            break
        try:
            entry_status(directory)
            if directory.is_dir() and any(path.suffix.casefold() == ".dll" and path.is_file() for path in islice(directory.iterdir(), 2048)):
                found.add(str(directory.resolve(strict=True)))
        except (OSError, RuntimeError, ValueError):
            continue
    return sorted(found, key=str.casefold)
