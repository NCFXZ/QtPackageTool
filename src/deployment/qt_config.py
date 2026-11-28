# SPDX-License-Identifier: GPL-3.0-or-later

"""Read runtime paths using the same INI escaping and lists as Qt itself."""

from pathlib import Path

from build.paths import source_file


def read_qt_paths(executable_dir: Path, qt_major: int) -> dict:
    from PyQt6.QtCore import QSettings

    filenames = (f"qt{qt_major}.conf", "qt.conf") if qt_major >= 6 else ("qt.conf",)
    for filename in filenames:
        config = executable_dir / filename
        if not config.is_file():
            continue
        config = source_file(config)
        if config.stat().st_size > 1024 * 1024:
            raise ValueError(f"Qt runtime configuration is too large: {filename}")
        settings = QSettings(str(config), QSettings.Format.IniFormat)
        settings.setFallbacksEnabled(False)
        settings.beginGroup("Paths")
        values = {key.casefold(): settings.value(key) for key in settings.childKeys()}
        if settings.status() != QSettings.Status.NoError:
            raise ValueError(f"Cannot read Qt runtime configuration: {filename}")
        for key, value in values.items():
            if not isinstance(value, str) and not (isinstance(value, list) and all(isinstance(item, str) for item in value)):
                raise ValueError(f"Invalid Qt runtime path value: {key}")
        return values
    return {}


def runtime_path(executable_dir: Path, boundary: Path, paths: dict, key: str, default: str) -> Path:
    prefix, value = paths.get("prefix", "."), paths.get(key, default)
    if not isinstance(prefix, str) or not isinstance(value, str):
        raise ValueError(f"Qt runtime path must be a single path: {key}")
    result = (executable_dir / prefix / value).resolve()
    if not result.is_relative_to(boundary):
        raise ValueError(f"Qt runtime path points outside the package: {key}")
    return result
