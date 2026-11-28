# SPDX-License-Identifier: GPL-3.0-or-later

"""Passive Qt kit inspection and explicitly requested, bounded tool probes.

Finding a kit is intentionally separate from deciding whether it can build a
particular project. In particular, a CMake or static kit need not ship qmake or
windeployqt. Importing this module does not load Qt or Windows services.
"""

import re
import struct
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .models import CLANG_CL, MINGW, MSVC


MAX_METADATA_BYTES = 1024 * 1024
TOOL_NAMES = (
    "qmake", "windeployqt", "qmlimportscanner", "qtpaths", "qtpaths6",
    "qt-cmake", "androiddeployqt", "macdeployqt", "lrelease", "moc", "rcc",
)


def _read(path: Path) -> str:
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_METADATA_BYTES + 1)
        return data.decode("utf-8-sig", errors="replace") if len(data) <= MAX_METADATA_BYTES else ""
    except OSError:
        return ""


def normalize_arch(value: str) -> str:
    value = value.casefold().strip()
    if value in ("arm64", "aarch64", "arm64-v8a") or value.endswith(("arm64", "aarch64")):
        return "arm64"
    if value in ("x64", "amd64", "x86_64") or value.endswith("_64"):
        return "x86_64"
    if value in ("x86", "i386", "i486", "i586", "i686") or value.endswith("_32"):
        return "x86"
    if value in ("arm", "armv7", "armeabi-v7a"):
        return "arm"
    if value in ("wasm32", "wasm64"):
        return value
    return ""


def kit_root(directory: Path) -> Path:
    directory = Path(directory)
    return directory.parent if directory.name.casefold() == "bin" else directory


@dataclass(frozen=True)
class KitCapabilities:
    version: str = ""
    major: int = 0
    arch: str = ""
    compiler_kind: str = ""
    linkage: str = "unknown"
    platform: str = "unknown"
    tools: dict[str, str] = field(default_factory=dict)
    modules: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    cmake_package: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def can_qmake(self) -> bool:
        return "qmake" in self.tools

    @property
    def can_cmake(self) -> bool:
        return self.cmake_package

    @property
    def can_deploy(self) -> bool:
        return self.linkage == "static" or self.major == 4 or "windeployqt" in self.tools


def inspect_kit(directory: Path) -> KitCapabilities:
    """Read installed metadata only; never execute tools during discovery."""
    root = kit_root(directory)
    bin_dir = root / "bin"
    config = _read(root / "mkspecs" / "qconfig.pri")
    info = {}
    for name, operation, value in re.findall(r"(?m)^[ \t]*(QT_\w+|QMAKE_\w+)[ \t]*(\+?=)[ \t]*([^\r\n#]+)", config):
        info[name] = (info.get(name, "") + " " + value.strip()).strip() if operation == "+=" else value.strip()
    header = _read(root / "include" / "QtCore" / "qglobal.h")
    config_header = _read(root / "include" / "QtCore" / "qconfig.h")
    header += config_header
    extras = ""
    versions = []
    modules = set()
    cmake_root = root / "lib" / "cmake"
    try:
        for package in cmake_root.iterdir():
            match = re.fullmatch(r"Qt([56])([A-Za-z0-9_]+)", package.name)
            if not package.is_dir() or not match:
                continue
            modules.add("Qt" + match[2])
            if match[2] == "Core":
                versions.append(_read(package / f"{package.name}ConfigVersion.cmake"))
                extras += _read(package / f"{package.name}ConfigExtras.cmake")
                extras += _read(package / f"{package.name}ConfigExtrasMkspecDir.cmake")
    except OSError:
        pass
    version = info.get("QT_VERSION", "")
    if not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", version):
        match = re.search(r'#\s*define\s+QT_VERSION_STR\s+"(\d+\.\d+(?:\.\d+)?)"', header)
        if not match:
            match = re.search(r'set\(\s*PACKAGE_VERSION\s+"?(\d+\.\d+(?:\.\d+)?)', "\n".join(versions), re.I)
        if not match:
            match = next((found for part in (root.name, root.parent.name) if (found := re.fullmatch(r"\d+\.\d+(?:\.\d+)?", part))), None)
        version = match[1] if match and match.lastindex else match[0] if match else ""
    major = int(version.partition(".")[0]) if version else 0
    arch = normalize_arch(info.get("QT_ARCH", ""))
    if not arch:
        match = re.search(r'QT_TARGET_ARCH\s+"?([\w-]+)', extras)
        arch = normalize_arch(match[1] if match else root.name)
    tools = {}
    for name in TOOL_NAMES:
        found = next((candidate for suffix in (".exe", "", ".bat") if (candidate := bin_dir / (name + suffix)).is_file()), None)
        if found is not None:
            tools[name] = str(found.resolve())
    cmake_package = "QtCore" in modules
    # ConfigExtras also contains generic conditional Android/Wasm code in a
    # Windows kit. Only concrete mkspec values describe the installed target.
    specs = re.findall(r'(?:QT_QMAKE_TARGET_MKSPEC\s+"?|/mkspecs/)([\w+-]+)', extras)
    default_spec = _read(root / "mkspecs" / "default" / "qmake.conf")
    specs.extend(re.findall(r"(?:\.\./|mkspecs/)(win32-[\w+-]+|macx-[\w+-]+|linux-[\w+-]+)", default_spec))
    context = " ".join((root.name, info.get("QMAKE_XSPEC", ""), info.get("QMAKE_SPEC", ""), *specs)).casefold()
    if "android" in context:
        target_platform = "android"
    elif "wasm" in context or "emscripten" in context:
        target_platform = "wasm"
    elif "ios" in context:
        target_platform = "ios"
    elif "macx" in context or "macos" in context or "clang_64" in context:
        target_platform = "macos"
    elif "linux" in context or "gcc_64" in context:
        target_platform = "linux"
    elif any(word in context for word in ("win32", "mingw", "msvc", "clang-cl")):
        target_platform = "windows"
    else:
        target_platform = "unknown"
    if "clang" in context and any(word in context for word in ("msvc", "clang-cl", "clang_cl")):
        compiler_kind = CLANG_CL
    elif "msvc" in context or info.get("QT_MSVC_MAJOR_VERSION", "").isdigit():
        compiler_kind = MSVC
    elif "mingw" in context or "win32-g++" in context or info.get("QT_GCC_MAJOR_VERSION", "").isdigit():
        compiler_kind = MINGW
    else:
        compiler_kind = ""
    shared = False
    static_archive = False
    try:
        for binary in bin_dir.iterdir():
            match = re.fullmatch(r"Qt([56])([A-Za-z0-9_]+)\.dll", binary.name, re.I)
            legacy = re.fullmatch(r"Qt([A-Za-z0-9_]+?)(?:d)?4\.dll", binary.name, re.I)
            if match:
                module = match[2]
                if module.endswith("d") and (module == "Cored" or (bin_dir / f"Qt{match[1]}{module[:-1]}.dll").is_file()):
                    module = module[:-1]
                modules.add("Qt" + module)
            elif legacy:
                modules.add("Qt" + legacy[1])
            if re.fullmatch(r"Qt[56]Cored?\.dll|QtCored?4\.dll", binary.name, re.I):
                shared = True
                if target_platform == "unknown":
                    target_platform = "windows"
                if not arch:
                    try:
                        with binary.open("rb") as stream:
                            start = stream.read(64)
                            if start[:2] == b"MZ" and len(start) == 64:
                                offset, = struct.unpack_from("<I", start, 60)
                                stream.seek(offset)
                                pe = stream.read(6)
                                if pe[:4] == b"PE\0\0":
                                    arch = {0x14C: "x86", 0x8664: "x86_64", 0xAA64: "arm64"}.get(struct.unpack_from("<H", pe, 4)[0], "")
                    except (OSError, struct.error):
                        pass
        for binary in (root / "lib").glob("*Core*"):
            if ".so" in binary.name or binary.suffix == ".dylib":
                shared = True
            if binary.suffix == ".a" and not binary.name.endswith(".dll.a"):
                static_archive = True
    except OSError:
        pass
    qt_config = info.get("QT_CONFIG", "").split()
    static_config = "static" in qt_config or re.search(r"#\s*define\s+QT_STATIC\b", config_header)
    shared_config = "shared" in qt_config or re.search(r"#\s*define\s+QT_FEATURE_shared\s+1\b", config_header)
    linkage = "static" if static_config else "shared" if shared_config or shared else "static" if static_archive else "unknown"
    warnings = []
    if major not in (4, 5, 6):
        warnings.append("The Qt version could not be identified as Qt 4, 5 or 6.")
    if not arch:
        warnings.append("The target architecture is unknown.")
    if linkage == "unknown":
        warnings.append("Static or shared Qt linkage could not be determined.")
    if target_platform == "unknown":
        warnings.append("The target platform is unknown.")
    warnings.append("Detected capabilities are not a record of a verified build.")
    return KitCapabilities(version, major, arch, compiler_kind, linkage, target_platform, tools, tuple(sorted(modules)), tuple(warnings), cmake_package)


def probe_kit(directory: Path, timeout: float = 5.0) -> dict[str, dict]:
    """Explicit tool probe for a selected kit; output is bounded when read."""
    timeout = min(30.0, max(0.1, float(timeout)))
    capabilities = inspect_kit(directory)
    results = {}
    for name in ("qmake", "windeployqt", "qtpaths", "qmlimportscanner"):
        executable = capabilities.tools.get(name)
        if not executable:
            continue
        argument = "--help" if name in ("windeployqt", "qmlimportscanner") else "--version"
        try:
            with tempfile.TemporaryFile() as output:
                completed = subprocess.run(
                    [executable, argument], stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                    timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                output.seek(0)
                data = output.read(MAX_METADATA_BYTES)
            text = data.decode("utf-8", errors="replace")
            results[name] = {
                "returncode": completed.returncode, "output": text,
                "options": sorted(set(re.findall(r"(?<!\w)--[a-z][a-z0-9-]*", text))),
            }
        except (OSError, subprocess.SubprocessError) as exc:
            results[name] = {"error": str(exc)}
    return results


def deep_probe_kit(directory: Path, compiler, **kwargs) -> dict:
    from .probes import deep_probe_kit as probe
    return probe(directory, compiler, **kwargs)


def compatibility_status(directory: Path, compiler=None, evidence: dict | None = None) -> dict:
    from .probes import compatibility_status as status
    return status(directory, compiler, evidence)


def dependency_suggestions(project: Path, build_dir: Path | None = None) -> list[str]:
    from .suggestions import dependency_suggestions as suggestions
    return suggestions(project, build_dir)
