# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import Path
import re

from PyQt6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QTranslator


def tr(source: str) -> str:
    return QCoreApplication.translate("QtPackageTool", source)


ERROR_FIELDS = {
    "mode": "Packaging Method", "configuration": "Build Mode", "output_format": "Package Format",
    "backend": "Target Platform", "runtime_policy": "Compiler Runtime", "install": "Use Project Install Rules",
    "list_targets": "Read Targets", "keep_failed": "Keep Failed Build Files", "smoke_test": "Smoke Test",
    "targets": "Build Targets", "cmake_arguments": "Extra CMake Arguments", "qmake_arguments": "Extra qmake Arguments",
    "smoke_arguments": "Startup Arguments", "dependency_paths": "DLL Folders", "preset": "CMake Preset",
    "toolchain_file": "CMake Toolchain File", "package_name": "Package Name", "package_version": "Package Version",
    "qml_source": "QML Source Folder", "smoke_working_directory": "Working Folder", "smoke_timeout": "Duration (seconds)",
    "idle_warning_seconds": "No-output Reminder", "stage_timeout": "Stage Timeout", "total_timeout": "Total Timeout",
    "installer_timeout": "Installer Timeout", "translation_languages": "Translation Languages", "no_translations": "Skip Translations",
    "no_opengl_sw": "Skip Software OpenGL", "no_system_d3d_compiler": "Skip System D3D Compiler", "exclude_patterns": "Exclude Patterns",
    "archive_symbols": "Archive Debug Symbols", "installer_app_id": "Application ID", "publisher": "Publisher",
    "installer_icon": "Installer Icon", "license_file": "License File", "installer_languages": "Installer Languages",
    "desktop_shortcut": "Desktop Shortcut", "runtime_redist": "Official Runtime Installer", "sign_tool": "SignTool",
    "sign_certificate": "Certificate File", "sign_thumbprint": "Certificate Thumbprint", "sign_timestamp": "Timestamp Server",
    "project": "Project", "output": "Output Folder", "qt": "Qt Kit", "compiler": "Compiler",
    "release": "Release Mode", "clean": "Clean Build Files", "keep_build": "Keep Build Files", "jobs": "Parallel Jobs",
}

# Base modules keep stable English errors and stay independent of the UI. Only
# the presentation boundary translates these application-owned templates.
ERROR_PATTERNS = (
    (r"Invalid (?P<field>[a-z_]+): (?P<value>.*)", "Invalid {field}: {value}"),
    (r"(?P<field>[a-z_]+) must be a boolean\.", "{field} must be a boolean."),
    (r"(?P<field>[a-z_]+) must be a list of non-empty strings\.", "{field} must be a list of non-empty strings."),
    (r"(?P<field>[a-z_]+) must be a single-line string\.", "{field} must be a single-line string."),
    (r"(?P<field>[a-z_]+) must be between (?P<minimum>[\d.]+) and (?P<maximum>[\d.]+) seconds\.", "{field} must be between {minimum} and {maximum} seconds."),
    (r"Unknown build options: (?P<names>.*)", "Unknown build options: {names}"),
    (r"Profile (?P<field>[a-z_]+) must be a single-line path\.", "Profile {field} must be a single-line path."),
    (r"Profile (?P<field>[a-z_]+) must be a boolean\.", "Profile {field} must be a boolean."),
    (r"Unsupported package format: (?P<value>.*)", "Unsupported package format: {value}"),
    (r"Signing failed for (?P<path>.*?): (?P<detail>.*)", "Signing failed for {path}: {detail}"),
    (r"Signature verification failed for (?P<path>.*?)\.", "Signature verification failed for {path}."),
    (r"Inno Setup could not create the installer \((?P<status>[^)]+)\): (?P<detail>.*)", "Inno Setup could not create the installer ({status}): {detail}"),
    (r"Required source file not found: (?P<path>.*)", "Required source file not found: {path}"),
    (r"Unsupported source file: (?P<path>.*)", "Unsupported source file: {path}"),
    (r"Invalid path inside the package: (?P<path>.*)", "Invalid path inside the package: {path}"),
    (r"Destination is outside the package: (?P<path>.*)", "Destination is outside the package: {path}"),
    (r"Linked or unsupported reparse deployment path is not allowed: (?P<path>.*)", "Linked or unsupported reparse deployment path is not allowed: {path}"),
    (r"Dependency search directory not found: (?P<path>.*)", "Dependency search directory not found: {path}"),
    (r"Dependency architecture mismatch: (?P<detail>.*)", "Dependency architecture mismatch: {detail}"),
    (r"Conflicting DLLs in dependency search paths: (?P<path>.*)", "Conflicting DLLs in dependency search paths: {path}"),
    (r"Required DLLs missing from the package and Windows system folders: (?P<detail>.*)", "Required DLLs missing from the package and Windows system folders: {detail}"),
    (r"Required QML modules are unavailable: (?P<detail>.*)", "Required QML modules are unavailable: {detail}"),
    (r"Qt runtime path points outside the package: (?P<field>.*)", "Qt runtime path points outside the package: {field}"),
    (r"Could not read PE imports from (?P<path>.*?): (?P<detail>.*)", "Could not read PE imports from {path}: {detail}"),
    (r"Installer (?P<field>[a-z_]+) was not found: (?P<path>.*)", "Installer {field} was not found: {path}"),
    (r"Smoke test failed for (?P<path>.*?): (?P<detail>.*)", "Smoke test failed for {path}: {detail}"),
    (r"Could not read QML source \((?P<detail>.*)\)", "Could not read QML source ({detail})"),
    (r"(?P<tool>[^\r\n]+\.exe) not found: (?P<path>.*)", "{tool} not found: {path}"),
    (r"could not start (?P<tool>[^:]+): (?P<detail>.*)", "Could not start {tool}: {detail}"),
    (r"CMake did not report the requested build configuration (?P<value>.*)\.", "CMake did not report the requested build configuration {value}."),
    (r"Unknown CMake executable targets: (?P<targets>.*?)\. Available: (?P<available>.*)", "Unknown CMake executable targets: {targets}. Available: {available}"),
)

ERROR_PREFIXES = {
    "A runtime file conflicts with the project: ": "A runtime file conflicts with the project: {value}",
    "Unsupported Microsoft runtime policy: ": "Unsupported Microsoft runtime policy: {value}",
    "A required runtime was not found in the selected Redist folder: ": "A required runtime was not found in the selected Redist folder: {value}",
    "The Microsoft runtime has the wrong architecture: ": "The Microsoft runtime has the wrong architecture: {value}",
    "The Microsoft runtime changed while it was being copied: ": "The Microsoft runtime changed while it was being copied: {value}",
    "The copied Microsoft runtime has the wrong architecture: ": "The copied Microsoft runtime has the wrong architecture: {value}",
    "An exclusion matches a required or runtime-sensitive file: ": "An exclusion matches a required or runtime-sensitive file: {value}",
    "A platform package link points outside the package: ": "A platform package link points outside the package: {value}",
    "Select an existing .pro or CMakeLists.txt file: ": "Select an existing .pro or CMakeLists.txt file: {value}",
    "Qt dependency is outside the selected kit: ": "Qt dependency is outside the selected kit: {value}",
    "Resource source contains the build directory: ": "Resource source contains the build directory: {value}",
    "Select an existing companion executable: ": "Select an existing companion executable: {value}",
    "Executable not found: ": "Executable not found: {value}",
    "Module library is outside the build and executable folders: ": "Module library is outside the build and executable folders: {value}",
    "Build tool is outside the selected installation: ": "Build tool is outside the selected installation: {value}",
    "The CMake install rules did not install selected executables: ": "The CMake install rules did not install selected executables: {value}",
    "Invalid Qt QML import: ": "Invalid Qt QML import: {value}",
    "QML source folder not found: ": "QML source folder not found: {value}",
    "Resource destination already exists: ": "Resource destination already exists: {value}",
    "Resource source overlaps the package: ": "Resource source overlaps the package: {value}",
    "Unexpected intermediate directory: ": "Unexpected intermediate directory: {value}",
    "Qt runtime configuration is too large: ": "Qt runtime configuration is too large: {value}",
    "Cannot read Qt runtime configuration: ": "Cannot read Qt runtime configuration: {value}",
    "Invalid Qt runtime path value: ": "Invalid Qt runtime path value: {value}",
    "Qt runtime path must be a single path: ": "Qt runtime path must be a single path: {value}",
    "CMake toolchain file not found: ": "CMake toolchain file not found: {value}",
    "CMake argument cannot change the packaging build directory or command: ": "CMake argument cannot change the packaging build directory or command: {value}",
    "Unexpected CMake source directory or argument: ": "Unexpected CMake source directory or argument: {value}",
    "CMake path is outside the build directory: ": "CMake path is outside the build directory: {value}",
}


def error_text(error) -> str:
    """Translate recognized application errors while retaining tool output and paths."""
    source = str(error)
    translated = tr(source)
    if translated != source:
        return translated
    for pattern, template in ERROR_PATTERNS:
        match = re.fullmatch(pattern, source, re.DOTALL)
        if match:
            parameters = match.groupdict()
            if "field" in parameters:
                parameters["field"] = tr(ERROR_FIELDS.get(parameters["field"], parameters["field"]))
            if "status" in parameters:
                parameters["status"] = tr({"timed_out": "Timed Out", "cancelled": "Cancelled", "failed": "Failed", "exited": "Exited"}.get(parameters["status"], parameters["status"]))
            if "detail" in parameters:
                parameters["detail"] = tr(parameters["detail"])
            try:
                return tr(template).format(**parameters)
            except (KeyError, IndexError, ValueError):
                return source
    for prefix, template in ERROR_PREFIXES.items():
        if source.startswith(prefix):
            return tr(template).format(value=source[len(prefix):])
    return source


def preferred_language(locale: QLocale) -> str:
    for language in locale.uiLanguages():
        code = language.split("-")[0]
        if code == "zh":
            return "zh_CN"
        if code == "en":
            return "en"
    return "en"


def load_translators(language: str, resources: Path) -> list[QTranslator]:
    if language != "zh_CN":
        return []

    from qfluentwidgets import FluentTranslator

    locale = QLocale(language)
    qt = QTranslator()
    qt.load(locale, "qtbase", "_", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))
    app = QTranslator()
    if not app.load(str(resources / "i18n" / "zh_CN.qm")):
        raise RuntimeError("Could not load the Simplified Chinese translation.")
    return [translator for translator in (qt, FluentTranslator(locale), app) if not translator.isEmpty()]
