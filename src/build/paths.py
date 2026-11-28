# SPDX-License-Identifier: GPL-3.0-or-later

"""Validate package paths and resource entries without following linked destinations."""

import os
import re
import stat
from pathlib import Path


def is_safe_reparse_info(info) -> bool:
    """Allow known non-redirecting data providers; unknown tags fail closed.

    Tags are Windows SDK IO_REPARSE_TAG values. Cloud variants differ only
    in bits 12-15; symlinks/junctions always carry the name-surrogate bit.
    """
    if stat.S_ISLNK(info.st_mode):
        return False
    tag = getattr(info, "st_reparse_tag", 0)
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    if not reparse and not tag:
        return True
    return not tag & 0x20000000 and (tag & 0xFFFF0FFF == 0x9000001A or tag in (0x9000001C, 0x80000017, 0x80000013))


def entry_status(path: Path) -> os.stat_result | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    # Windows name-surrogate reparse points redirect access, including junctions.
    if not is_safe_reparse_info(info):
        raise ValueError(f"Linked or unsupported reparse deployment path is not allowed: {path}")
    return info


def deployment_path(root: Path, destination: str) -> Path:
    # The UI and dependency config use one leading slash for the package root.
    relative = Path(destination.removeprefix("/"))
    if not relative.parts or relative.anchor or any(
        part.endswith((".", " ")) or re.search(r'[<>:"|?*\x00-\x1f]', part) or Path(part).is_reserved()
        for part in relative.parts
    ):
        raise ValueError(f"Invalid path inside the package: {destination}")

    target = root
    entry_status(target)
    for part in relative.parts:
        target = target / part
        entry_status(target)
    if not target.resolve().is_relative_to(root):
        raise ValueError(f"Destination is outside the package: {destination}")
    return target


def source_file(path: Path) -> Path:
    """Validate a regular source without resolving away a linked file or ancestor.

    Explicit project references may point outside the project tree. They still
    follow the same no-redirection rule as copied deployment resources.
    """
    path = path.absolute()
    info = entry_status(path)
    if info is None:
        raise FileNotFoundError(f"Required source file not found: {path}")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Unsupported source file: {path}")
    for parent in path.parents:
        entry_status(parent)
    return path.resolve(strict=True)


def resource_source(entry: dict) -> Path:
    source, destination = entry.get("Source"), entry.get("Destination")
    if not source or not destination:
        raise ValueError(f"Resource source and destination are required: {entry}")
    path = Path(source)
    info = entry_status(path)
    if info is None:
        raise FileNotFoundError(f"Required resource not found: {path}")
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise ValueError(f"Unsupported resource type: {path}")
    for parent in path.absolute().parents:
        entry_status(parent)
    return path.resolve(strict=True)


def remove_readonly(remove, path: str, failure) -> None:
    error = failure[1]
    if not isinstance(error, PermissionError):
        raise error
    info = entry_status(Path(path))
    if info is None or not info.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
        raise error
    if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
        raise error
    os.chmod(path, stat.S_IWRITE)
    remove(path)
