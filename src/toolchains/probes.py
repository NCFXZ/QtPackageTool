# SPDX-License-Identifier: GPL-3.0-or-later

"""Explicit, isolated compile/link/start checks for one selected desktop Qt kit."""

import hashlib
import json
import os
import platform
import tempfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from .capabilities import inspect_kit
from .models import CLANG_CL, MSVC


def compatibility_key(directory: Path, compiler=None) -> str:
    capabilities = inspect_kit(directory)
    directory = Path(directory).resolve()
    tools = [directory.parent / "mkspecs/qconfig.pri", *(Path(value) for value in capabilities.tools.values())]
    for module in ("Core", "Gui", "Widgets", "Qml", "Quick"):
        for suffix in ("", "d"):
            tools.append(directory / (f"Qt{capabilities.major}{module}{suffix}.dll" if capabilities.major >= 5 else f"Qt{module}{suffix}4.dll"))
    tools.append(directory.parent / "plugins/platforms/qoffscreen.dll")
    if compiler is not None:
        tools.extend(compiler.directory / name for name in ("gcc.exe", "g++.exe", "mingw32-make.exe", "as.exe", "ld.exe", "vcvarsall.bat"))
        if compiler.executable:
            tools.append(Path(compiler.executable))
        if compiler.kind in (MSVC, CLANG_CL) and compiler.directory.name.casefold() == "build":
            installation = compiler.directory.parents[2]
            for toolset in (installation / "VC/Tools/MSVC").glob((compiler.toolset or "*") + "*"):
                host = {"x86_64": "x64", "x86": "x86", "arm64": "arm64"}.get(compiler.host, "x64")
                target = {"x86_64": "x64", "x86": "x86", "arm64": "arm64"}.get(compiler.arch, compiler.arch)
                tools.extend(toolset / f"bin/Host{host}/{target}" / name for name in ("cl.exe", "link.exe", "lib.exe"))
        else:
            tools.append(compiler.directory / "bin/cl.exe")
            tools.extend(compiler.directory.parent.glob("*-mingw32/bin/as.exe"))
            tools.extend(compiler.directory.parent.glob("*-mingw32/bin/ld.exe"))
    from build.preflight import _find_tool
    tools.extend(path for name in ("cmake.exe", "ninja.exe", "jom.exe") if (path := _find_tool(name, directory)) is not None)
    stamps = []
    for path in sorted(set(tools), key=lambda item: str(item).casefold()):
        try:
            info = path.stat()
            stamps.append((os.path.normcase(str(path.resolve())), info.st_size, info.st_mtime_ns))
        except OSError:
            stamps.append((os.path.normcase(str(path.absolute())), None, None))
    value = {"kit": os.path.normcase(str(Path(directory).resolve())), "version": capabilities.version,
             "arch": capabilities.arch, "linkage": capabilities.linkage, "platform": capabilities.platform,
             "compiler": {**asdict(compiler), "directory": str(compiler.directory.resolve())} if compiler else None,
             "host": (platform.system(), platform.machine(), platform.version()), "files": stamps}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def compatibility_status(directory: Path, compiler=None, evidence: dict | None = None) -> dict:
    """Only matching explicit probe evidence may promote detected capabilities."""
    capabilities = inspect_kit(directory)
    detected = capabilities.major in (4, 5, 6)
    paired = False
    if compiler is not None and os.name == "nt":
        from .discovery import qt_toolchain
        paired = qt_toolchain(Path(directory)).matches(compiler)
    evidence = evidence if isinstance(evidence, dict) and evidence.get("key") == compatibility_key(directory, compiler) else {}
    modules = evidence.get("modules", {})
    modules = modules if isinstance(modules, dict) else {}
    built = sorted(name for name, result in modules.items() if isinstance(result, dict) and result.get("compiled") is True)
    ran = sorted(name for name, result in modules.items() if isinstance(result, dict) and result.get("started") is True)
    return {"status": "run_verified" if ran else "build_verified" if built else "paired" if paired else "detected" if detected else "unidentified",
            "detected": detected, "paired": paired, "build_verified": built, "run_verified": ran,
            "tested_utc": evidence.get("tested_utc", ""), "capabilities": capabilities.to_dict(),
            "routes": {"qmake": capabilities.can_qmake, "cmake": capabilities.can_cmake, "deployment": capabilities.can_deploy},
            "limitations": ["Verification applies only to the recorded probe modules, Release configuration and current host; it does not certify other projects or platforms."]}


def _source(module: str, major: int) -> tuple[str, str]:
    if module == "Core":
        return "core", '#include <QCoreApplication>\n#include <QTimer>\nint main(int argc,char **argv){QCoreApplication app(argc,argv);QTimer::singleShot(0,&app,SLOT(quit()));return app.exec();}\n'
    if module == "Widgets":
        return "core gui" + (" widgets" if major >= 5 else ""), '#include <QApplication>\n#include <QWidget>\n#include <QTimer>\nint main(int argc,char **argv){QApplication app(argc,argv);QWidget widget;QTimer::singleShot(0,&app,SLOT(quit()));return app.exec();}\n'
    return "core gui qml quick", '#include <QGuiApplication>\n#include <QQmlEngine>\n#include <QQmlComponent>\n#include <QDebug>\nint main(int argc,char **argv){QGuiApplication app(argc,argv);QQmlEngine engine;QQmlComponent component(&engine);component.setData("import QtQuick 2.0\\nItem {}",QUrl());QObject *item=component.create();if(!item){qCritical()<<component.errors();return 2;}delete item;return 0;}\n'


def deep_probe_kit(directory: Path, compiler, *, modules=("Core",), timeout: float = 120,
                   cancel_check=None, output_callback=None) -> dict:
    """Build and start generated samples; never evaluate a user's project.

    All processes belong to the existing Windows Job runner. Selected-kit
    runtime paths intentionally test the kit, not clean-machine portability.
    """
    from build.preflight import _find_tool
    from deployment.tools import run_tool
    from .capabilities import kit_root

    directory = Path(directory).resolve(strict=True)
    modules = tuple(dict.fromkeys(modules))
    if not modules or any(module not in ("Core", "Widgets", "Quick") for module in modules):
        raise ValueError("Select Core, Widgets or Quick for the compile/start check.")
    if isinstance(timeout, bool) or not 0 < float(timeout) <= 3600:
        raise ValueError("The compile/start check timeout must be between 0 and 3600 seconds.")
    capabilities = inspect_kit(directory)
    if os.name != "nt" or capabilities.platform not in ("windows", "unknown"):
        raise ValueError("The desktop compile/start check requires Windows and a Windows Qt kit.")
    from .discovery import find_build_tool, find_program, msvc_environment_command, parse_msvc_environment, qt_toolchain
    if compiler is None or not qt_toolchain(directory).matches(compiler):
        raise ValueError("Select a compatible compiler for the compile/start check.")
    initial_key = compatibility_key(directory, compiler)
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith(("QT_", "QML", "QMAKE", "QTWEBENGINE", "QTQUICK", "QSG_"))
                   and key.upper() not in ("PATH", "QTDIR", "CMAKE_PREFIX_PATH")}
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    if compiler.kind in (MSVC, CLANG_CL):
        command, cmdline, vcvars = msvc_environment_command(compiler)
        result = run_tool(command, cmdline=cmdline, timeout=min(float(timeout), 30), cancel_check=cancel_check,
                          working_directory=directory, output_callback=output_callback)
        if cancel_check:
            cancel_check()
        if result["status"] != "exited" or result["exit_code"] != 0:
            raise RuntimeError("Visual Studio environment setup failed: " + result.get("error", result["output"][-2000:]))
        environment.update(parse_msvc_environment(result["output"], vcvars))
    original_path = next((value for key, value in environment.items() if key.upper() == "PATH"), "")
    environment = {key: value for key, value in environment.items() if key.upper() != "PATH"}
    environment["PATH"] = os.pathsep.join((str(compiler.directory), str(directory), str(windows / "System32"), str(windows), original_path))
    environment.update(QT_PLUGIN_PATH=str(kit_root(directory) / "plugins"), QML_IMPORT_PATH=str(kit_root(directory) / "qml"),
                       QML2_IMPORT_PATH=str(kit_root(directory) / "qml"), QT_QPA_PLATFORM="offscreen")
    qmake = capabilities.tools.get("qmake")
    cmake = _find_tool("cmake.exe", directory) if not qmake else None
    ninja = _find_tool("ninja.exe", directory) if cmake else None
    path = environment["PATH"]
    make = (find_build_tool("jom.exe", directory, ("QtCreator/bin",), path) or find_program("nmake.exe", path)
            if compiler.kind in (MSVC, CLANG_CL) else compiler.directory / "mingw32-make.exe")
    results = {}
    with tempfile.TemporaryDirectory(prefix="qt-kit-check-") as temporary:
        for module in modules:
            if cancel_check:
                cancel_check()
            if module == "Quick" and capabilities.major < 5:
                results[module] = {"status": "unavailable", "compiled": False, "started": False, "error": "The Quick probe requires Qt 5 or Qt 6."}
                continue
            work = Path(temporary) / module
            work.mkdir()
            qt_modules, source = _source(module, capabilities.major)
            (work / "main.cpp").write_text(source, encoding="utf-8")
            if qmake:
                project = work / "probe.pro"
                project.write_text(f"TEMPLATE = app\nTARGET = probe\nQT = {qt_modules}\nCONFIG += console release\nCONFIG -= app_bundle debug debug_and_release\nSOURCES = main.cpp\nDESTDIR = {work.as_posix()}/out\n", encoding="utf-8")
                commands = [(Path(qmake), [str(project)])]
                if compiler.kind == CLANG_CL:
                    commands[0][1].extend((f"QMAKE_CC={compiler.executable}", f"QMAKE_CXX={compiler.executable}"))
                commands.append((Path(make) if make else Path("nmake.exe"), ["-f", "Makefile", *( ["-j2"] if compiler.kind not in (MSVC, CLANG_CL) or make and make.name.casefold() == "jom.exe" else [])]))
            else:
                if cmake is None or capabilities.major not in (5, 6):
                    results[module] = {"status": "unavailable", "compiled": False, "started": False, "error": "qmake or an installed Qt CMake package and CMake are required."}
                    continue
                components = qt_modules.title().split()
                (work / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.16)\nproject(Probe LANGUAGES CXX)\nset(CMAKE_CXX_STANDARD 17)\n"
                    + f"find_package(Qt{capabilities.major} REQUIRED COMPONENTS {' '.join(components)})\nadd_executable(probe main.cpp)\ntarget_link_libraries(probe PRIVATE "
                    + " ".join(f"Qt{capabilities.major}::{part}" for part in components) + ")\nset_target_properties(probe PROPERTIES RUNTIME_OUTPUT_DIRECTORY \"${CMAKE_BINARY_DIR}/out\")\n", encoding="utf-8")
                from build.cmake import configure_arguments
                from build.options import BuildOptions
                commands = [(cmake, configure_arguments(work / "CMakeLists.txt", work, directory, compiler, True, ninja, BuildOptions(configuration="Release"))),
                            (cmake, ["--build", str(work), "--config", "Release", "--parallel", "2"])]
            stages = []
            for executable, arguments in commands:
                result = run_tool(executable, arguments=arguments, timeout=float(timeout), cancel_check=cancel_check,
                                  working_directory=work, environment=environment, output_callback=output_callback, output_limit=65536)
                stages.append(result)
                if cancel_check:
                    cancel_check()
                if result["status"] != "exited" or result["exit_code"] != 0:
                    break
            compiled = len(stages) == 2 and all(stage["status"] == "exited" and stage["exit_code"] == 0 for stage in stages)
            if compiled:
                executable = next(iter(work.glob("out/**/probe.exe")), None)
                if executable is not None:
                    result = run_tool(executable, timeout=min(float(timeout), 30), cancel_check=cancel_check,
                                      working_directory=executable.parent, environment=environment, output_callback=output_callback, output_limit=65536)
                    stages.append(result)
            started = compiled and len(stages) == 3 and stages[-1]["status"] == "exited" and stages[-1]["exit_code"] == 0
            results[module] = {"status": "run_verified" if started else "build_verified" if compiled else "failed",
                               "compiled": compiled, "started": started, "stages": stages}
    changed = initial_key != compatibility_key(directory, compiler)
    record = {"ok": not changed and bool(results) and all(result.get("started") for result in results.values()), "key": "" if changed else initial_key,
              "tested_utc": datetime.now(timezone.utc).isoformat(), "configuration": "Release", "modules": results,
              "limitations": ["Generated sample checks use the selected kit's runtime paths and offscreen platform; they do not replace clean-machine, display, device or application acceptance."]}
    if changed:
        record["error"] = "The toolchain changed during the check; no verification record was saved."
    return record
