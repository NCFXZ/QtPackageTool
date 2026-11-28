# SPDX-License-Identifier: GPL-3.0-or-later

"""CMake file API replies and target selection independent of the process runner."""

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from toolchains.models import MSVC, Toolchain

from .paths import deployment_path
from .options import BuildOptions


CMAKE_BUILD_DIR = ".qt-cmake"
CMAKE_PACKAGE_DIR = ".qt-package"
CMAKE_PROJECT = "cmakelists.txt"
MAX_PRESET_BYTES = 1024 * 1024
MAX_PRESET_FILES = 128
MAX_PRESET_TOTAL_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class CMakeTargets:
    target: str
    build_targets: list[str]
    executable: Path
    shared_libraries: list[Path]
    module_libraries: list[Path]
    executables: dict[str, Path] = field(default_factory=dict)
    available_targets: tuple[str, ...] = ()


def configure_presets(project_dir: Path) -> list[str]:
    """Names of the visible configure presets in CMakePresets.json and CMakeUserPresets.json, following includes."""
    names: list[str] = []
    seen: set[Path] = set()
    total_bytes = 0

    def read(path: Path, depth: int = 0) -> None:
        nonlocal total_bytes
        try:
            resolved = path.resolve()
            if resolved in seen or depth > 16 or len(seen) >= MAX_PRESET_FILES or not resolved.is_file():
                return
            seen.add(resolved)
            with resolved.open("rb") as stream:
                data = stream.read(MAX_PRESET_BYTES + 1)
            total_bytes += len(data)
            if len(data) > MAX_PRESET_BYTES or total_bytes > MAX_PRESET_TOTAL_BYTES:
                return
            document = json.loads(data.decode("utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            return
        if not isinstance(document, dict):
            return
        includes = document.get("include")
        for include in includes if isinstance(includes, list) else ():
            if isinstance(include, str):
                read(resolved.parent / include, depth + 1)
        presets = document.get("configurePresets")
        for preset in presets if isinstance(presets, list) else ():
            name = preset.get("name") if isinstance(preset, dict) else None
            if isinstance(name, str) and name and not preset.get("hidden") and name not in names:
                names.append(name)

    for file_name in ("CMakePresets.json", "CMakeUserPresets.json"):
        read(Path(project_dir) / file_name)
    return names


def is_cmake_project(path: Path) -> bool:
    return path.name.casefold() == CMAKE_PROJECT


def configure_arguments(
    project: Path, build_dir: Path, qt_bin: Path, compiler: Toolchain,
    is_release: bool, ninja: Path | None, options: BuildOptions | None = None,
) -> list[str]:
    options = options or BuildOptions()
    extra = validate_configure_arguments(options.cmake_arguments)
    query = build_dir / ".cmake" / "api" / "v1" / "query" / "codemodel-v2"
    query.parent.mkdir(parents=True, exist_ok=True)
    query.touch()

    if compiler.kind in (MSVC, "clang-cl"):
        executable = getattr(compiler, "executable", "") or ("clang-cl.exe" if compiler.kind == "clang-cl" else "cl.exe")
        compilers = (str(executable), str(executable))
        generator = "NMake Makefiles"
        make_program = None
    else:
        compilers = (
            (compiler.directory / "gcc.exe").as_posix(),
            (compiler.directory / "g++.exe").as_posix(),
        )
        generator = "MinGW Makefiles"
        make_program = compiler.directory / "mingw32-make.exe"
    if ninja is not None:
        generator, make_program = "Ninja", ninja
    explicit_generator = next((extra[index + 1] if value == "-G" else value[2:].lstrip("=")
                               for index, value in reversed(list(enumerate(extra))) if value.startswith("-G")), "")
    if explicit_generator:
        generator = explicit_generator
        make_program = (compiler.directory / "mingw32-make.exe" if generator == "MinGW Makefiles"
                        else ninja if generator in ("Ninja", "Ninja Multi-Config") else None)
    # Let CMake itself resolve preset inheritance, includes, conditions and
    # environment expansion. -B always overrides the preset's binaryDir so
    # packaging never reuses or cleans the developer's normal build tree.
    args = ["-S", str(project.parent), "-B", str(build_dir)]
    if options.preset:
        args.extend(("--preset", options.preset))
    elif not options.toolchain_file and not _has_cache_variable(extra, "CMAKE_TOOLCHAIN_FILE"):
        if not explicit_generator:
            args.extend(("-G", generator))
        if generator in ("Ninja", "Ninja Multi-Config", "MinGW Makefiles", "NMake Makefiles", "NMake Makefiles JOM"):
            for name, value in zip(("CMAKE_C_COMPILER", "CMAKE_CXX_COMPILER"), compilers):
                if not _has_cache_variable(extra, name):
                    args.append(f"-D{name}={value}")
        if make_program is not None and not _has_cache_variable(extra, "CMAKE_MAKE_PROGRAM"):
            args.append(f"-DCMAKE_MAKE_PROGRAM={Path(make_program).as_posix()}")
    args.extend(extra)
    if options.toolchain_file:
        toolchain = Path(options.toolchain_file)
        if not toolchain.is_absolute():
            toolchain = project.parent / toolchain
        if not toolchain.is_file():
            raise FileNotFoundError(f"CMake toolchain file not found: {toolchain}")
        args.append(f"-DCMAKE_TOOLCHAIN_FILE={toolchain.resolve().as_posix()}")
    args.append(f"-DCMAKE_BUILD_TYPE={options.build_type(is_release)}")
    prefix = qt_bin.parent.as_posix()
    if not options.preset:
        # Keep third-party search roots while putting the selected Qt first.
        prefixes = [prefix]
        for value in _cache_values(extra, "CMAKE_PREFIX_PATH"):
            prefixes.extend(part for part in value.split(";") if part and part not in prefixes)
        args.append(f"-DCMAKE_PREFIX_PATH={';'.join(prefixes)}")
    # These package hints pin Qt without replacing inherited preset prefix
    # paths or editing the user's presets. Use config directories when present.
    for major in (4, 5, 6):
        package = qt_bin.parent / "lib" / "cmake" / f"Qt{major}"
        if (package / f"Qt{major}Config.cmake").is_file():
            args.extend((f"-DQt{major}_ROOT={prefix}", f"-DQt{major}_DIR={package.as_posix()}"))
            break
    return args


def validate_configure_arguments(arguments: tuple[str, ...] | list[str]) -> list[str]:
    """Reject commands that bypass configuration or redirect our build tree."""
    arguments = list(arguments)
    takes_value = False
    for value in arguments:
        if not isinstance(value, str) or not value or "\0" in value:
            raise ValueError("CMake arguments must be non-empty strings.")
        if takes_value:
            takes_value = False
            continue
        if value in ("-D", "-U", "-G", "-A", "-T"):
            takes_value = True
            continue
        if value.startswith(("-B", "-S", "-H", "-C", "-P", "-E")) or value.split("=", 1)[0] in (
            "--build", "--install", "--workflow", "--preset", "--presets-file", "--fresh",
            "--help", "--version", "--find-package", "--list-presets", "--open",
        ):
            raise ValueError(f"CMake argument cannot change the packaging build directory or command: {value}")
        if not value.startswith("-"):
            raise ValueError(f"Unexpected CMake source directory or argument: {value}")
    if takes_value:
        raise ValueError("A CMake argument is missing its value.")
    return arguments


def _cache_values(arguments: list[str], name: str) -> list[str]:
    normalized = [arguments[index + 1] if value == "-D" and index + 1 < len(arguments) else value[2:]
                  for index, value in enumerate(arguments) if value == "-D" or value.startswith("-D")]
    expression = re.compile(rf"^{re.escape(name)}(?::[^=]+)?=(.*)$")
    return [match.group(1) for value in normalized if (match := expression.match(value))]


def _has_cache_variable(arguments: list[str], name: str) -> bool:
    return bool(_cache_values(arguments, name))


def relative_path(root: Path, raw_path: str) -> Path:
    if not isinstance(raw_path, str) or not raw_path or raw_path.startswith(("/", "\\")):
        raise ValueError(f"CMake path is outside the build directory: {raw_path}")
    return deployment_path(root, raw_path)


def artifact_path(build_dir: Path, raw_path: str) -> Path:
    # Absolute CMake runtime output directories may place artifacts outside the build tree.
    if isinstance(raw_path, str) and Path(raw_path).is_absolute():
        return Path(os.path.normpath(raw_path))
    return relative_path(build_dir, raw_path)


def _read_configuration(build_dir: Path, is_release: bool, options: BuildOptions) -> dict:
    reply = build_dir / ".cmake" / "api" / "v1" / "reply"
    indexes = sorted(reply.glob("index-*.json"))
    if not indexes:
        raise ValueError("CMake did not write a file API reply.")
    index = json.loads(indexes[-1].read_text(encoding="utf-8"))
    codemodel_file = next(
        (item["jsonFile"] for item in index.get("objects", []) if item.get("kind") == "codemodel"), None
    )
    if codemodel_file is None:
        raise ValueError("CMake did not report the project targets.")
    codemodel = json.loads(relative_path(reply, codemodel_file).read_text(encoding="utf-8"))
    build_type = options.build_type(is_release)
    configurations = codemodel.get("configurations", [])
    configuration = next((item for item in configurations if item.get("name") == build_type), None)
    if configuration is None and len(configurations) == 1 and not configurations[0].get("name"):
        configuration = configurations[0]
    if configuration is None:
        raise ValueError(f"CMake did not report the requested build configuration {build_type!r}.")
    return configuration


def _read_targets(build_dir: Path, is_release: bool, options: BuildOptions) -> tuple[dict, dict[str, Path], list[Path], list[Path], list[str]]:
    configuration = _read_configuration(build_dir, is_release, options)
    reply = build_dir / ".cmake" / "api" / "v1" / "reply"

    executables, shared_libraries, module_libraries, module_targets = {}, [], [], []
    for entry in configuration.get("targets", []):
        target_file = relative_path(reply, entry.get("jsonFile", ""))
        target = json.loads(target_file.read_text(encoding="utf-8"))
        artifacts = [
            artifact_path(build_dir, item.get("path", ""))
            for item in target.get("artifacts", [])
        ]
        target_type = target.get("type")
        if target_type == "EXECUTABLE":
            executable = next((path for path in artifacts if path.suffix.casefold() == ".exe"), None)
            if executable is not None:
                executables[target["name"]] = executable
        elif target_type == "SHARED_LIBRARY":
            shared_libraries.extend(path for path in artifacts if path.suffix.casefold() == ".dll")
        elif target_type == "MODULE_LIBRARY":
            dlls = [path for path in artifacts if path.suffix.casefold() == ".dll"]
            if dlls:
                module_libraries.extend(dlls)
                if target.get("name"):
                    module_targets.append(target["name"])

    return configuration, executables, shared_libraries, module_libraries, module_targets


def list_targets(build_dir: Path, is_release: bool = True, options: BuildOptions | None = None) -> dict[str, Path]:
    """List executable targets without selecting or building any of them."""
    _, executables, _, _, _ = _read_targets(build_dir, is_release, options or BuildOptions())
    return executables


def read_codemodel(build_dir: Path, is_release: bool, options: BuildOptions | None = None) -> CMakeTargets:
    """Select one or more executable targets from CMake's evaluated codemodel."""
    options = options or BuildOptions()
    configuration, executables, shared_libraries, module_libraries, module_targets = _read_targets(
        build_dir, is_release, options
    )
    available = tuple(executables)
    if options.targets:
        if options.targets != ("*",):
            missing = set(options.targets) - executables.keys()
            if missing:
                raise ValueError(f"Unknown CMake executable targets: {', '.join(sorted(missing))}. Available: {', '.join(available)}")
            executables = {name: executables[name] for name in options.targets}
    elif len(executables) > 1:
        projects = configuration.get("projects", [])
        root_names = {project.get("name") for project in projects if "parentIndex" not in project}
        preferred = {name: path for name, path in executables.items() if name in root_names}
        if len(preferred) != 1:
            all_names = {project.get("name") for project in projects}
            preferred = {name: path for name, path in executables.items() if name in all_names}
        if len(preferred) != 1:
            raise ValueError(
                "The CMake project has several executables. "
                f"Select the targets to package: {', '.join(sorted(executables))}"
            )
        executables = preferred
    if not executables:
        raise ValueError("The CMake project does not define an executable target.")
    target_name, executable = next(iter(executables.items()))
    build_targets = list(dict.fromkeys((*executables, *module_targets)))
    return CMakeTargets(target_name, build_targets, executable, shared_libraries, module_libraries, executables, available)


def install_arguments(build_dir: Path, destination: Path, is_release: bool = True, options: BuildOptions | None = None) -> list[str]:
    """Install through the project's own rules into our isolated staging tree."""
    return ["--install", str(build_dir), "--prefix", str(destination), "--config", (options or BuildOptions()).build_type(is_release)]
