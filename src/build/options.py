# SPDX-License-Identifier: GPL-3.0-or-later

"""Serializable project build settings shared by the desktop app and CLI."""

from dataclasses import asdict, dataclass, fields
from math import isfinite
from pathlib import PureWindowsPath
import re


CONFIGURATIONS = ("Release", "Debug", "RelWithDebInfo", "MinSizeRel")
BACKENDS = ("windows", "android", "wasm", "linux", "macos")


@dataclass(frozen=True)
class BuildOptions:
    mode: str = "build"
    configuration: str = ""
    targets: tuple[str, ...] = ()
    preset: str = ""
    cmake_arguments: tuple[str, ...] = ()
    qmake_arguments: tuple[str, ...] = ()
    toolchain_file: str = ""
    install: bool = False
    list_targets: bool = False
    keep_failed: bool = True
    smoke_test: bool = False
    smoke_arguments: tuple[str, ...] = ()
    smoke_timeout: float = 10.0
    dependency_paths: tuple[str, ...] = ()
    output_format: str = "folder"
    package_name: str = ""
    package_version: str = "1.0.0"
    backend: str = "windows"
    qml_source: str = ""
    smoke_working_directory: str = ""
    idle_warning_seconds: float = 120.0
    stage_timeout: float = 0.0
    total_timeout: float = 0.0
    installer_timeout: float = 900.0
    translation_languages: tuple[str, ...] = ()
    no_translations: bool = False
    no_opengl_sw: bool = False
    no_system_d3d_compiler: bool = False
    exclude_patterns: tuple[str, ...] = ()
    archive_symbols: bool = False
    installer_app_id: str = ""
    publisher: str = ""
    installer_icon: str = ""
    license_file: str = ""
    installer_languages: tuple[str, ...] = ("english",)
    desktop_shortcut: bool = False
    runtime_policy: str = "external"
    runtime_redist: str = ""
    sign_tool: str = ""
    sign_certificate: str = ""
    sign_thumbprint: str = ""
    sign_timestamp: str = ""

    def __post_init__(self) -> None:
        for name, allowed in (
            ("mode", ("build", "deploy")),
            ("configuration", ("", *CONFIGURATIONS)),
            ("output_format", ("folder", "zip", "inno")),
            ("backend", BACKENDS),
            ("runtime_policy", ("external", "redist", "app-local")),
        ):
            if getattr(self, name) not in allowed:
                raise ValueError(f"Invalid {name}: {getattr(self, name)!r}")
        for name in ("install", "list_targets", "keep_failed", "smoke_test", "no_translations", "no_opengl_sw",
                     "no_system_d3d_compiler", "archive_symbols", "desktop_shortcut"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name} must be a boolean.")
        for name in ("targets", "cmake_arguments", "qmake_arguments", "smoke_arguments", "dependency_paths",
                     "translation_languages", "exclude_patterns", "installer_languages"):
            values = getattr(self, name)
            allow_empty = name in ("cmake_arguments", "qmake_arguments", "smoke_arguments")
            if not isinstance(values, (list, tuple)) or not all(
                isinstance(item, str) and (item or allow_empty) and "\0" not in item for item in values
            ):
                raise ValueError(f"{name} must be a list of non-empty strings.")
            object.__setattr__(self, name, tuple(values))
        for name in ("preset", "toolchain_file", "package_name", "package_version", "qml_source", "smoke_working_directory",
                     "installer_app_id", "publisher", "installer_icon", "license_file", "runtime_redist", "sign_tool",
                     "sign_certificate", "sign_thumbprint", "sign_timestamp"):
            value = getattr(self, name)
            if not isinstance(value, str) or "\0" in value or "\n" in value or "\r" in value:
                raise ValueError(f"{name} must be a single-line string.")
        for name, minimum, maximum in (("smoke_timeout", 0.1, 3600), ("idle_warning_seconds", 1, 86400),
                                       ("stage_timeout", 0, 604800), ("total_timeout", 0, 604800),
                                       ("installer_timeout", 0, 604800)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not isfinite(value) or not minimum <= value <= maximum:
                raise ValueError(f"{name} must be between {minimum} and {maximum} seconds.")
        if self.no_translations and self.translation_languages:
            raise ValueError("Choose translation languages or disable translations, not both.")
        if self.package_name and (self.package_name in (".", "..") or self.package_name.endswith((".", " "))
                                 or re.search(r'[<>:"/\\|?*\x00-\x1f]', self.package_name)
                                 or PureWindowsPath(self.package_name).is_reserved()):
            raise ValueError("Package name must be a valid single Windows filename.")
        if self.output_format == "inno" and not re.fullmatch(r"\d+(?:\.\d+){0,3}", self.package_version):
            raise ValueError("Installer version must have one to four numeric components.")

    @classmethod
    def from_dict(cls, value: dict | None) -> "BuildOptions":
        if value is None:
            return cls()
        if not isinstance(value, dict):
            raise ValueError("Build options must be a JSON object.")
        unknown = set(value) - {field.name for field in fields(cls)}
        if unknown:
            raise ValueError(f"Unknown build options: {', '.join(sorted(unknown))}")
        return cls(**value)

    def to_dict(self) -> dict:
        result = asdict(self)
        return {name: list(value) if isinstance(value, tuple) else value for name, value in result.items()}

    def build_type(self, is_release: bool = True) -> str:
        return self.configuration or ("Release" if is_release else "Debug")

    @property
    def is_debug(self) -> bool:
        return self.configuration == "Debug"
