# SPDX-License-Identifier: GPL-3.0-or-later

"""Explain project-specific prerequisites before running a build or deployment."""

import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from toolchains.capabilities import KitCapabilities, inspect_kit
from toolchains.models import CLANG_CL, MINGW, MSVC, Toolchain

from .paths import deployment_path, resource_source


@dataclass(frozen=True)
class PreflightIssue:
    severity: str
    code: str
    message: str
    path: str = ""
    template: str = ""
    parameters: dict = field(default_factory=dict)


def display_issue(issue: PreflightIssue | dict, translate=None) -> str:
    """Translate application-owned templates without changing paths/tool names."""
    values = asdict(issue) if isinstance(issue, PreflightIssue) else issue
    message = values.get("message", "")
    template = values.get("template") or message
    translated = translate(template) if translate else template
    try:
        return translated.format(**values.get("parameters", {})) if values.get("parameters") else translated
    except (KeyError, IndexError, ValueError):
        return message


@dataclass
class PreflightReport:
    capabilities: KitCapabilities
    issues: list[PreflightIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)

    @property
    def errors(self) -> list[PreflightIssue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    def to_dict(self) -> dict:
        return {"ok": self.ok, "capabilities": self.capabilities.to_dict(), "issues": [asdict(issue) for issue in self.issues]}

    def format_text(self, translate=None) -> str:
        translate = translate or (lambda value: value)
        lines = [translate("Preflight passed." if self.ok else "Preflight needs attention.")]
        lines.extend(f"[{translate(issue.severity.upper())}] {display_issue(issue, translate)}" + (f" ({issue.path})" if issue.path else "") for issue in self.issues)
        return "\n".join(lines)


def _option(options, name: str, default=None):
    return options.get(name, default) if isinstance(options, dict) else getattr(options, name, default)


def _find_tool(name: str, qt_bin: Path) -> Path | None:
    for root in qt_bin.parents[:3]:
        for relative in ("CMake_64/bin", "CMake/bin", "Ninja", "QtCreator/bin"):
            candidate = root / "Tools" / relative / name
            if candidate.is_file():
                return candidate
    for raw_path in os.environ.get("PATH", "").split(os.pathsep):
        directory = Path(raw_path.strip('"'))
        if directory.is_absolute() and (candidate := directory / name).is_file():
            return candidate
    return None


def windows_path_warnings(paths, *, encoding: str | None = None, long_paths: bool | None = None) -> list[dict]:
    """Report legacy-tool path risks; these are advice, not Unicode restrictions."""
    if encoding is None:
        try:
            import ctypes
            encoding = f"cp{ctypes.windll.kernel32.GetACP()}"
        except (AttributeError, OSError):
            encoding = "utf-8"
    if long_paths is None:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as key:
                value, kind = winreg.QueryValueEx(key, "LongPathsEnabled")
            long_paths = kind == winreg.REG_DWORD and value == 1
        except (ImportError, OSError):
            long_paths = False
    issues = []
    for raw in dict.fromkeys(str(path) for path in paths):
        try:
            raw.encode(encoding, errors="strict")
        except (LookupError, UnicodeEncodeError):
            issues.append({"code": "paths.codepage", "message": "This path contains characters outside the Windows ANSI code page; older Qt tools or compilers may not support it.", "path": raw})
        if len(raw) > 180 and not long_paths:
            issues.append({"code": "paths.windows_long", "message": "Windows long-path support is not enabled or could not be confirmed; older build tools may reject this path.", "path": raw})
    return issues


def preflight(
    project: Path, qt_bin: Path, compiler: Toolchain | None, output: Path,
    *, options=None, external_sources=(),
) -> PreflightReport:
    """Check a selected project without evaluating its CMake/qmake code.

    Output writability is tested using a temporary file in the nearest existing
    directory. The project, output contents and global environment are unchanged.
    """
    project, qt_bin, output = Path(project), Path(qt_bin), Path(output)
    capabilities = inspect_kit(qt_bin)
    report = PreflightReport(capabilities)

    def add(severity: str, code: str, message: str, path="", **parameters) -> None:
        report.issues.append(PreflightIssue(severity, code, message.format(**parameters) if parameters else message, str(path), message, parameters))

    mode = _option(options, "mode", "build")
    deploy_only = mode in ("deploy", "deployment", "exe", "existing") or project.suffix.casefold() == ".exe"
    cmake_project = project.name.casefold() == "cmakelists.txt"
    list_targets = bool(_option(options, "list_targets", False))
    backend = _option(options, "backend", "windows")
    if not project.is_file():
        add("error", "project.missing", "Select an existing project file or executable.", project)
    elif deploy_only and project.suffix.casefold() != ".exe":
        add("error", "project.executable", "Deployment mode requires an existing .exe file.", project)
    elif not deploy_only and not (cmake_project or project.suffix.casefold() == ".pro"):
        add("error", "project.format", "Select a .pro or CMakeLists.txt project.", project)
    if not qt_bin.is_dir():
        add("error", "kit.missing", "The selected Qt tools directory does not exist.", qt_bin)
    if capabilities.major not in (4, 5, 6):
        add("error", "kit.version", "The Qt version could not be identified from installed metadata.", qt_bin)
    if backend == "windows" and capabilities.platform not in ("windows", "unknown"):
        add("error", "kit.platform", "This is a {platform} kit; select its matching deployment backend.", qt_bin, platform=capabilities.platform)
    if not capabilities.arch:
        add("warning", "kit.architecture", "The Qt target architecture is unknown; it will be checked against the built binary.")
    if capabilities.linkage == "unknown":
        add("warning", "kit.linkage", "Qt linkage is unknown; deployment will inspect the produced executable.")
    if not deploy_only:
        if compiler is None:
            add("error", "compiler.missing", "Select a compatible compiler for this Qt kit.")
        else:
            # Import lazily: passive capabilities remain independent of Windows services.
            from toolchains.discovery import qt_toolchain
            kit = qt_toolchain(qt_bin)
            if not kit.matches(compiler):
                add("error", "compiler.incompatible", "The compiler architecture or ABI does not match the Qt kit.")
            if compiler.kind in (MSVC, CLANG_CL):
                if not kit.msvc:
                    add("warning", "compiler.abi_unknown", "The Qt kit's MSVC ABI version is unknown; compatibility has not been verified.")
                if not (compiler.directory / "vcvarsall.bat").is_file():
                    add("error", "compiler.environment", "Visual Studio environment setup is missing.", compiler.directory)
                if compiler.kind == CLANG_CL:
                    clang = Path(compiler.executable) if compiler.executable else compiler.directory / "clang-cl.exe"
                    if not clang.is_file():
                        add("error", "compiler.clang", "clang-cl.exe is missing.", clang)
            elif compiler.kind == MINGW:
                for executable in ("gcc.exe", "g++.exe"):
                    if not (compiler.directory / executable).is_file():
                        add("error", "compiler.program", "Required compiler program is missing: {executable}", compiler.directory, executable=executable)
                if not cmake_project and not (compiler.directory / "mingw32-make.exe").is_file():
                    add("error", "compiler.make", "mingw32-make.exe is missing.", compiler.directory)
        if cmake_project:
            if _find_tool("cmake.exe", qt_bin) is None:
                add("error", "cmake.missing", "CMake is not available in the Qt installation or the absolute PATH directories.")
            if not capabilities.can_cmake and capabilities.major >= 5:
                add("warning", "cmake.package", "The kit's installed CMake package was not found; project configuration must resolve Qt explicitly.")
        elif "qmake" not in capabilities.tools:
            add("error", "qmake.missing", "This qmake project requires qmake.exe; the selected kit only supports other build paths.", qt_bin)
    if not list_targets and backend == "windows" and capabilities.linkage != "static" and capabilities.major != 4 and "windeployqt" not in capabilities.tools:
        add("error", "deploy.tool", "Shared Qt deployment requires windeployqt.exe from the selected kit.", qt_bin)
    configuration = _option(options, "configuration", "") or ("Release" if _option(options, "is_release", True) else "Debug")
    release_core = "QtCore4.dll" if capabilities.major == 4 else f"Qt{capabilities.major}Core.dll"
    debug_core = "QtCored4.dll" if capabilities.major == 4 else f"Qt{capabilities.major}Cored.dll"
    runtime_debug = configuration == "Debug" and (qt_bin / debug_core).is_file()
    if not list_targets and capabilities.linkage == "shared" and capabilities.platform in ("windows", "unknown"):
        core_name = debug_core if runtime_debug else release_core
        if not (qt_bin / core_name).is_file():
            add("error", "runtime.configuration", "The selected {configuration} Qt runtime is missing: {core_name}", qt_bin, configuration=configuration, core_name=core_name)
        elif configuration == "Debug" and not runtime_debug:
            add("warning", "runtime.release_only", "This release-only Qt kit will use its release runtime for the Debug application.", qt_bin)
    if deploy_only and project.is_file():
        try:
            from deployment.pe import read_pe_imports
            machine, imports = read_pe_imports(project)
            binary_arch = {0x14C: "x86", 0x8664: "x86_64", 0xAA64: "arm64"}.get(machine)
            if capabilities.arch and binary_arch and binary_arch != capabilities.arch:
                add("error", "runtime.architecture", "Executable architecture {binary_arch} does not match Qt {qt_arch}.", project, binary_arch=binary_arch, qt_arch=capabilities.arch)
            qt_majors = set()
            debug_modes = set()
            for name in imports:
                lowered = name.casefold()
                modern = re.fullmatch(r"qt([56])[a-z0-9_]+\.dll", lowered)
                legacy = re.fullmatch(r"qt[a-z0-9_]+4\.dll", lowered)
                if modern:
                    qt_majors.add(int(modern[1]))
                elif legacy:
                    qt_majors.add(4)
                core = re.fullmatch(r"qt[56]core(d)?\.dll|qtcore(d)?4\.dll", lowered)
                if core:
                    debug_modes.add(bool(core[1] or core[2]))
            if qt_majors and qt_majors != {capabilities.major}:
                versions = ", ".join(str(major) for major in sorted(qt_majors))
                add("error", "runtime.qt_version", "The executable imports Qt {versions}, but the selected kit is Qt {major}.", project, versions=versions, major=capabilities.major)
            if debug_modes and debug_modes != {runtime_debug}:
                add("error", "runtime.mode", "The executable's Qt runtime does not match the selected {configuration} configuration.", project, configuration=configuration)
            if qt_majors and capabilities.linkage == "static":
                add("error", "runtime.linkage", "The executable imports Qt DLLs, but the selected kit is static Qt.", project)
            if not qt_majors:
                add("warning", "runtime.qt_unknown", "No direct Qt DLL import was found; the Qt version and mode cannot be inferred from this executable alone.", project)
        except (OSError, ValueError) as exc:
            add("error", "runtime.executable", "The executable could not be inspected: {error}", project, error=str(exc))
    try:
        resolved_output = output.resolve()
        nearest = resolved_output
        while not nearest.exists() and nearest != nearest.parent:
            nearest = nearest.parent
        if not nearest.is_dir():
            raise OSError("The output path is not a directory.")
        with tempfile.TemporaryFile(dir=nearest):
            pass
        if shutil.disk_usage(nearest).free < 512 * 1024 * 1024:
            add("warning", "output.space", "Less than 512 MiB of free space remains on the output volume.", nearest)
        if len(str(resolved_output)) > 180 or len(str(project.resolve())) > 180:
            add("warning", "paths.length", "Long paths may exceed the limits of older Qt tools or compilers.")
        destinations = {}
        for entry in external_sources:
            source = resource_source(entry)
            target = deployment_path(resolved_output, entry["Destination"])
            key = str(target).casefold()
            previous = destinations.get(key)
            if previous is not None and previous != source:
                add("error", "resources.collision", "Multiple resources use the same package destination.", entry["Destination"])
            for other_target, other_source in destinations.items():
                other = Path(other_target)
                if (target.is_relative_to(other) and other_source.is_file()) or (other.is_relative_to(target) and source.is_file()):
                    add("error", "resources.parent_collision", "A resource file is also used as a parent directory.", entry["Destination"])
            destinations[key] = source
            if source.is_dir() and resolved_output.is_relative_to(source):
                add("error", "resources.recursion", "A resource source contains the output directory.", source)
    except (OSError, RuntimeError, ValueError) as exc:
        add("error", "output.resources", "Output or resource validation failed: {error}", output, error=str(exc))
    if capabilities.major == 4:
        add("warning", "qt.legacy", "Qt 4 uses legacy deployment rules and requires a matching legacy compiler.")
    if capabilities.linkage == "static":
        add("warning", "qt.static_plugins", "Static Qt plugins must be linked by the project; deployment cannot add an unlinked plugin.")
    if os.name == "nt":
        for issue in windows_path_warnings((project.resolve(), qt_bin.resolve(), output.resolve(), *((compiler.directory,) if compiler else ()))):
            add("warning", issue["code"], issue["message"], issue["path"])
    add("info", "verification.boundary", "Capability detection does not certify this Qt/compiler/architecture combination as tested.")
    return report
