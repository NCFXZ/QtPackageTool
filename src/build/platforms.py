# SPDX-License-Identifier: GPL-3.0-or-later

"""Native-host and SDK-backed Qt deployment outside Windows desktop.

These adapters run the installed toolchains; they do not emulate another host,
install SDKs, change project sources or claim device/browser acceptance.
"""

import hashlib
import json
import os
import platform
import re
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import zipfile
from codecs import getincrementaldecoder
from datetime import datetime, timezone
from pathlib import Path

from .cmake import _cache_values, is_cmake_project, validate_configure_arguments
from .options import BuildOptions
from toolchains.capabilities import inspect_kit


_LIMIT = 128 * 1024
_INTERNAL = {"CMakeFiles", ".cmake", "_deps", ".qt-intermediates", ".git"}
_BUILD_SUFFIXES = {".o", ".obj", ".a", ".lib", ".pdb", ".ilk", ".cpp", ".c", ".h", ".pro", ".pri", ".cmake", ".ninja", ".d"}


def _check(cancel_check):
    if cancel_check:
        cancel_check()


def _linux_dependency_environment(environment: dict) -> dict:
    clean = {key: value for key, value in environment.items() if not key.startswith("QT_") and key != "LD_LIBRARY_PATH"}
    clean.update(LC_ALL="C", LANG="C", LANGUAGE="C")
    return clean


def _linux_qt_outside(package: Path, text: str) -> bool:
    root = package.resolve(strict=True)
    for line in text.splitlines():
        if "libQt" not in line or "=>" not in line:
            continue
        raw = re.sub(r"\s+\(0x[0-9a-fA-F]+\)\s*$", "", line.split("=>", 1)[1].strip())
        path = Path(raw)
        if not path.is_absolute() or not path.resolve(strict=True).is_relative_to(root):
            return True
    return False


def _redirect(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0) & 0x20000000)


def _find(name: str, qt_bin: Path, environment: dict) -> Path | None:
    names = (name + ".exe", name) if os.name == "nt" else (name,)
    directories = [qt_bin]
    for parent in qt_bin.parents[:3]:
        directories.extend((parent / "Tools/CMake_64/bin", parent / "Tools/Ninja"))
    path = next((value for key, value in environment.items() if key.casefold() == "path"), "")
    directories.extend(Path(value.strip('"')) for value in path.split(os.pathsep) if value and Path(value.strip('"')).is_absolute())
    for directory in directories:
        for executable in names:
            candidate = directory / executable
            if candidate.is_file():
                return candidate.resolve()
    return None


def _setting(options: BuildOptions, name: str, environment: dict, *aliases: str) -> str:
    value = environment.get(name, "") or next((environment.get(alias, "") for alias in aliases if environment.get(alias)), "")
    arguments = list(options.cmake_arguments) + list(options.qmake_arguments)
    for index, item in enumerate(arguments):
        if item == "-D" and index + 1 < len(arguments):
            item = arguments[index + 1]
        elif item.startswith("-D"):
            item = item[2:]
        if match := re.fullmatch(re.escape(name) + r"(?::[^=]+)?=(.*)", item):
            value = match[1]
    return value


def _host_qt(qt_bin: Path) -> Path | None:
    candidates = {"Windows": ("mingw_64", "msvc2022_64", "msvc2019_64"), "Darwin": ("macos", "clang_64"), "Linux": ("gcc_64",)}.get(platform.system(), ())
    return next((qt_bin.parent.parent / name for name in candidates
                 if (qt_bin.parent.parent / name / "lib/cmake/Qt6CoreTools/Qt6CoreToolsConfig.cmake").is_file()), None)


def inspect_platform_environment(project: Path, qt_bin: Path, options: BuildOptions, environ: dict | None = None) -> dict:
    """Check host and SDK availability without executing a tool or project."""
    environment = dict(os.environ if environ is None else environ)
    project, qt_bin = Path(project).absolute(), Path(qt_bin).absolute()
    backend, host = options.backend, platform.system()
    issues, warnings, tools = [], [], {}
    capabilities = inspect_kit(qt_bin)
    if backend not in ("android", "wasm", "linux", "macos"):
        issues.append("Select android, wasm, linux or macos for the platform backend.")
    if backend == "linux" and host != "Linux":
        issues.append("Linux packages require a Linux host and matching Qt kit. Windows does not provide a native Linux build environment.")
    if backend == "macos" and host != "Darwin":
        issues.append("macOS packages require a macOS host, Xcode tools and matching Qt kit.")
    if not qt_bin.is_dir():
        issues.append(f"Qt bin directory does not exist: {qt_bin}")
    if capabilities.platform not in (backend, "unknown"):
        issues.append(f"The selected Qt kit targets {capabilities.platform}, not {backend}. Select the matching target-platform Qt installation.")
    elif capabilities.platform == "unknown":
        warnings.append("The selected Qt target platform could not be identified from concrete installed metadata; configuration must resolve the target toolchain.")
    if not project.exists():
        issues.append(f"Project does not exist: {project}")
    if options.output_format == "inno":
        issues.append("Inno output is available for Windows desktop. Use folder or zip for this backend.")
    windows_options = ("no_translations", "translation_languages", "no_opengl_sw", "no_system_d3d_compiler",
                       "runtime_redist", "sign_tool", "sign_certificate", "sign_thumbprint", "sign_timestamp",
                       "installer_app_id", "publisher", "installer_icon", "license_file", "desktop_shortcut")
    requested = [name for name in windows_options if getattr(options, name)]
    if options.runtime_policy != "external":
        requested.append("runtime_policy")
    if options.installer_languages != ("english",):
        requested.append("installer_languages")
    if requested:
        issues.append("These deployment options require the Windows backend: " + ", ".join(requested))
    if options.smoke_test:
        issues.append("Platform adapters do not run device/browser smoke tests. Use target-platform acceptance tools after deployment.")
    if options.mode == "deploy":
        if backend == "macos" and project.is_dir() and project.suffix == ".app":
            executable = _find("macdeployqt", qt_bin, environment)
            if executable:
                tools["macdeployqt"] = str(executable)
            else:
                issues.append("macdeployqt was not found in the selected Qt kit.")
        else:
            issues.append("Existing-artifact platform deployment currently accepts a macOS .app. Android and WebAssembly require the project build rules.")
    else:
        if not project.is_file() or not (is_cmake_project(project) or project.suffix.casefold() == ".pro"):
            issues.append("Select a CMakeLists.txt or .pro project for this backend.")
        if is_cmake_project(project):
            executable = _find("cmake", qt_bin, environment)
            if executable:
                tools["cmake"] = str(executable)
            else:
                issues.append("CMake was not found. Install CMake or add its absolute bin directory to PATH.")
            ninja = _find("ninja", qt_bin, environment)
            if ninja:
                tools["ninja"] = str(ninja)
        else:
            qmake = _find("qmake", qt_bin, environment)
            if qmake:
                tools["qmake"] = str(qmake)
            elif os.name == "nt" and (qt_bin / "target_qt.conf").is_file() and (host_qt := _host_qt(qt_bin)):
                qmake = _find("qmake", host_qt / "bin", {})
                if qmake:
                    tools["qmake"] = str(qmake)
                    tools["qtconf"] = str(qt_bin / "target_qt.conf")
            if "qmake" not in tools:
                issues.append("A native qmake executable (and matching host Qt for wrapper-based kits) was not found.")
            make = _find("mingw32-make" if os.name == "nt" else "make", qt_bin, environment)
            if not make and os.name == "nt":
                for parent in qt_bin.parents[:3]:
                    for candidate in sorted((parent / "Tools").glob("mingw*/bin/mingw32-make.exe"), reverse=True):
                        make = candidate.resolve()
                        break
                    if make:
                        break
            if make:
                tools["make"] = str(make)
            else:
                issues.append("The native make tool was not found for the qmake backend.")
        if (backend in ("android", "wasm") or options.toolchain_file) and is_cmake_project(project):
            toolchain = Path(options.toolchain_file) if options.toolchain_file else qt_bin.parent / "lib/cmake/Qt6/qt.toolchain.cmake"
            if not toolchain.is_absolute():
                toolchain = project.parent / toolchain
            if toolchain.is_file():
                tools["toolchain"] = str(toolchain.resolve())
            else:
                issues.append("This cross-platform CMake job needs the selected Qt kit's qt.toolchain.cmake (Qt 6), or an explicit toolchain_file. Qt 5 kits can use qmake.")
        if host_qt := _host_qt(qt_bin):
            tools["host_qt"] = str(host_qt)
    if backend == "android":
        sdk = _setting(options, "ANDROID_SDK_ROOT", environment, "ANDROID_HOME")
        ndk = _setting(options, "ANDROID_NDK_ROOT", environment, "ANDROID_NDK_HOME")
        java_home = _setting(options, "JAVA_HOME", environment)
        if not sdk or not (Path(sdk) / "platform-tools").is_dir() or not (Path(sdk) / "build-tools").is_dir():
            issues.append("Android SDK is missing or incomplete. Set ANDROID_SDK_ROOT with platform-tools, build-tools and the required platform SDK installed.")
        else:
            environment["ANDROID_SDK_ROOT"] = sdk
        if not ndk or not (Path(ndk) / "build/cmake/android.toolchain.cmake").is_file():
            issues.append("Android NDK is missing. Set ANDROID_NDK_ROOT to the NDK version supported by the selected Qt kit.")
        else:
            environment["ANDROID_NDK_ROOT"] = ndk
        javac = Path(java_home) / "bin" / ("javac.exe" if os.name == "nt" else "javac") if java_home else _find("javac", qt_bin, environment)
        if not javac or not javac.is_file():
            issues.append("A JDK was not found. Set JAVA_HOME to the JDK supported by the selected Qt/Gradle version.")
        else:
            environment["JAVA_HOME"] = str(javac.parent.parent)
    if backend == "wasm":
        emsdk = environment.get("EMSDK", "")
        emroot = Path(emsdk) / "upstream/emscripten" if emsdk else None
        if not emroot or not (emroot / "cmake/Modules/Platform/Emscripten.cmake").is_file():
            issues.append("Emscripten SDK is missing. Activate the Emscripten version required by this Qt kit and set EMSDK.")
        else:
            environment["EMSCRIPTEN"] = str(emroot)
            environment["EMSCRIPTEN_ROOT"] = str(emroot)
            tools["emscripten"] = str(emroot)
            configuration = Path(environment.get("EM_CONFIG", "")) if environment.get("EM_CONFIG") else Path(emsdk) / ".emscripten"
            compiler = emroot / ("emcc.bat" if os.name == "nt" else "emcc")
            if not compiler.is_file() or not configuration.is_file():
                issues.append("The Emscripten SDK is not activated or is incomplete. Run emsdk activate for the Qt-supported version and load emsdk_env before building.")
            else:
                environment["EM_CONFIG"] = str(configuration)
            if not environment.get("EMSDK_NODE") and not _find("node", qt_bin, environment):
                node = next((path for path in sorted((Path(emsdk) / "node").glob("*/bin/node*"), reverse=True)
                             if path.name in ("node", "node.exe") and path.is_file()), None)
                if node:
                    environment["EMSDK_NODE"] = str(node)
                else:
                    issues.append("The Emscripten Node.js runtime was not found. Activate the complete emsdk environment.")
    directories = [str(qt_bin)]
    if "host_qt" in tools:
        directories.append(str(Path(tools["host_qt"]) / "bin"))
    for name in ("ninja", "make"):
        if name in tools:
            directories.append(str(Path(tools[name]).parent))
    if "emscripten" in tools:
        directories.append(tools["emscripten"])
    path_name = next((key for key in environment if key.casefold() == "path"), "PATH")
    environment[path_name] = os.pathsep.join((*directories, environment.get(path_name, "")))
    return {"ok": not issues, "backend": backend, "host": host, "issues": issues, "warnings": warnings,
            "capabilities": capabilities.to_dict(), "tools": tools, "environment": environment}


def _run(command: list[str], cwd: Path, environment: dict, cancel_check, log, idle_seconds: float) -> str:
    """Run one command with bounded diagnostics and whole-process-tree cancellation."""
    _check(cancel_check)
    if os.name == "nt":
        from PyQt6.QtCore import QCoreApplication, QEventLoop, QTimer
        from .process import BuildProcess
        application = QCoreApplication.instance() or QCoreApplication([])
        loop, state = QEventLoop(), {"tail": "", "code": None, "error": None, "activity": time.monotonic()}
        process = BuildProcess(loop)
        def output(text, _):
            state["tail"] = (state["tail"] + text)[-_LIMIT:]
            state["activity"] = time.monotonic()
            try:
                log(text.rstrip())
            except BaseException as exc:
                state["error"] = exc
                process.terminate()
        def finished(code):
            state["code"] = code
            loop.quit()
        def failed(message):
            state["error"] = state["error"] or RuntimeError(message)
            loop.quit()
        def tick():
            try:
                _check(cancel_check)
                if time.monotonic() - state["activity"] >= idle_seconds:
                    log(f"Still running without output: {Path(command[0]).name}. Cancellation remains available.")
                    state["activity"] = time.monotonic()
            except BaseException as exc:
                state["error"] = exc
                process.terminate()
        process.output.connect(output)
        process.finished.connect(finished)
        process.failed.connect(failed)
        timer = QTimer(loop)
        timer.setInterval(100)
        timer.timeout.connect(tick)
        process.start(Path(command[0]), command[1:], str(cwd), environment)
        timer.start()
        try:
            loop.exec()
        finally:
            timer.stop()
            if process.running:
                process._complete(error="Platform command interrupted; process tree terminated.")
        if state["error"]:
            raise state["error"]
        if state["code"]:
            raise RuntimeError(f"{Path(command[0]).name} exited with code {state['code']}:\n{state['tail']}")
        return state["tail"]
    process = subprocess.Popen(command, cwd=cwd, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, bufsize=0)
    os.set_blocking(process.stdout.fileno(), False)
    decoder, tail, activity = getincrementaldecoder("utf-8")("replace"), "", time.monotonic()
    exited_at, eof = None, False
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                _check(cancel_check)
                if process.poll() is not None and exited_at is None:
                    exited_at = time.monotonic()
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                if exited_at is not None and (eof or time.monotonic() - exited_at > 1):
                    break
                for key, _ in selector.select(timeout=0.1):
                    block = os.read(key.fd, 65536)
                    if not block:
                        eof = True
                        selector.unregister(process.stdout)
                        break
                    text = decoder.decode(block)
                    tail = (tail + text)[-_LIMIT:]
                    log(text.rstrip())
                    activity = time.monotonic()
                if time.monotonic() - activity >= idle_seconds:
                    log(f"Still running without output: {Path(command[0]).name}. Cancellation remains available.")
                    activity = time.monotonic()
        if process.returncode:
            raise RuntimeError(f"{Path(command[0]).name} exited with code {process.returncode}:\n{tail}")
        return tail
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)
        process.stdout.close()


def _safe_copy(source: Path, destination: Path, cancel_check=None, *, runtime_only=False) -> None:
    source = source.resolve(strict=True)
    destination.mkdir(parents=True, exist_ok=True)
    for parent, directories, files in os.walk(source, followlinks=False):
        _check(cancel_check)
        directories[:] = [name for name in directories if not runtime_only or name not in _INTERNAL]
        target = destination / Path(parent).relative_to(source)
        target.mkdir(parents=True, exist_ok=True)
        for name in list(directories) + files:
            item = Path(parent) / name
            if _redirect(item):
                resolved = item.resolve(strict=True)
                if not resolved.is_relative_to(source):
                    raise ValueError(f"Runtime link points outside the package source: {item}")
                # Even an absolute link into the source app must become a
                # relative link into the copied app, which survives publication.
                relative = os.path.relpath(destination / resolved.relative_to(source), target)
                os.symlink(relative, target / name, target_is_directory=item.is_dir())
                if name in directories:
                    directories.remove(name)
            elif item.is_file():
                if runtime_only and (item.suffix.casefold() in _BUILD_SUFFIXES or item.name.startswith(("Makefile", "CMakeCache", "build.ninja", ".ninja"))):
                    continue
                shutil.copy2(item, target / name)


def _collect_outputs(build: Path, package: Path, backend: str, options: BuildOptions, cancel_check=None) -> None:
    if backend == "android":
        artifacts = sorted(path for path in build.rglob("*") if path.is_file() and path.suffix.casefold() in (".apk", ".aab"))
        if not artifacts:
            raise ValueError("The Android build produced no APK or AAB. Check the project's apk/aab targets and deployment settings.")
        for artifact in artifacts:
            _check(cancel_check)
            if not artifact.resolve(strict=True).is_relative_to(build.resolve(strict=True)):
                raise ValueError(f"Android build artifact points outside the build directory: {artifact}")
            try:
                with zipfile.ZipFile(artifact) as archive:
                    names = archive.namelist()
                    manifest = "AndroidManifest.xml" if artifact.suffix.casefold() == ".apk" else "base/manifest/AndroidManifest.xml"
                    if manifest not in names:
                        raise ValueError(f"Android manifest is missing from {artifact.name}.")
            except zipfile.BadZipFile as exc:
                raise ValueError(f"The Android artifact is not a valid APK/AAB archive: {artifact}") from exc
            relative = artifact.relative_to(build)
            target = package / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(artifact, target)
        return
    if backend == "wasm":
        html_files = [path for path in build.rglob("*.html") if not any(part in _INTERNAL for part in path.relative_to(build).parts)]
        wasm_files = [path for path in build.rglob("*.wasm") if not any(part in _INTERNAL for part in path.relative_to(build).parts)]
        if not html_files or not wasm_files:
            raise ValueError("The WebAssembly build must produce HTML, JavaScript and WASM. Use the Qt application finalization/deployment rules in the project.")
        for wasm in wasm_files:
            if not any(wasm.with_suffix(suffix).is_file() for suffix in (".js", ".mjs")):
                raise ValueError(f"WebAssembly JavaScript loader is missing for {wasm.name}.")
        _safe_copy(build, package, cancel_check, runtime_only=True)
        return
    if not any(package.iterdir()):
        raise ValueError("The CMake install rules produced no files. Add install() and the corresponding Qt deployment script to the project.")
    magic = {b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"}
    binaries = []
    for path in package.rglob("*"):
        _check(cancel_check)
        if path.is_file() and not path.is_symlink():
            with path.open("rb") as stream:
                if stream.read(4) in magic:
                    binaries.append(path)
    if not binaries:
        raise ValueError("Install rules produced no native executable or shared library. A resource-only install is not an application package.")


def _configured_targets(build: Path) -> dict[str, list[str]]:
    reply = build / ".cmake/api/v1/reply"
    result = {}
    for path in sorted(reply.glob("target-*.json")):
        value = json.loads(path.read_text(encoding="utf-8"))
        if value.get("type") in ("EXECUTABLE", "SHARED_LIBRARY", "MODULE_LIBRARY"):
            result[value["name"]] = [item.get("path", "") for item in value.get("artifacts", [])]
    if not result:
        for makefile in sorted(build.rglob("Makefile")):
            value = makefile.read_text(encoding="utf-8", errors="replace")
            match = re.search(r"(?m)^TARGET\s*=\s*([^\r\n]+)", value)
            if match:
                result[match[1].strip()] = [str(makefile.relative_to(build))]
    if not result:
        raise ValueError("The configured project reported no deployable targets.")
    return result


def _report(directory: Path, metadata: dict, cancel_check=None) -> None:
    from deployment.reports import _redact
    entries = []
    for parent, directories, names in os.walk(directory, followlinks=False):
        links = []
        for name in list(directories):
            item = Path(parent) / name
            if _redirect(item):
                if not item.resolve(strict=True).is_relative_to(directory.resolve()):
                    raise ValueError(f"Report link points outside the package: {item}")
                directories.remove(name)
                links.append(name)
        for name in sorted(names + links):
            _check(cancel_check)
            path = Path(parent) / name
            if path.name == "QtPackageTool-platform-report.json":
                continue
            entry = {"path": path.relative_to(directory).as_posix()}
            if _redirect(path):
                if not path.resolve(strict=True).is_relative_to(directory.resolve()):
                    raise ValueError(f"Report link points outside the package: {path}")
                entry["link"] = os.readlink(path)
            elif path.is_file():
                digest = hashlib.sha256()
                entry["size"] = path.stat().st_size
                if metadata.get("status") != "failed":
                    with path.open("rb") as stream:
                        while block := stream.read(1024 * 1024):
                            _check(cancel_check)
                            digest.update(block)
                    entry["sha256"] = digest.hexdigest()
            entries.append(entry)
            if len(entries) > 100000:
                raise ValueError("The platform package contains too many files to report.")
    metadata = {**metadata, "schema": 1, "created_utc": datetime.now(timezone.utc).isoformat(), "files": entries,
                "verification": "Tool execution and output checks only; device, browser, signing and clean target-system acceptance have not been performed."}
    for number in range(1, 100001):
        name = "QtPackageTool-platform-report" + ("" if number == 1 else f"-{number}") + ".json"
        try:
            with (directory / name).open("x", encoding="utf-8") as stream:
                json.dump(_redact(metadata), stream, ensure_ascii=False, indent=2, default=str)
            break
        except FileExistsError:
            continue
    else:
        raise FileExistsError("Too many existing platform report names.")


def _publish(package: Path, output: Path, name: str) -> Path:
    if not name or name in (".", "..") or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith((".", " ")):
        raise ValueError("Package name must be a valid single filename.")
    for number in range(1, 100001):
        candidate = output / (name if number == 1 else f"{name}-{number}")
        lock = candidate.with_name(candidate.name + ".qt-publish-lock")
        try:
            stream = lock.open("x")
        except FileExistsError:
            continue
        try:
            stream.close()
            if candidate.exists() or candidate.is_symlink():
                continue
            for delay in (0.05, 0.15, 0.3, 0.7, None):
                try:
                    package.rename(candidate)
                    return candidate
                except OSError as exc:
                    if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                        raise
                    time.sleep(delay)
        finally:
            lock.unlink(missing_ok=True)
    raise FileExistsError("Too many existing output names.")


def _protected_runtime_files(package: Path, backend: str, cancel_check):
    magic = {b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"}
    result = []
    for path in package.rglob("*"):
        _check(cancel_check)
        if path.is_symlink() or not path.is_file():
            continue
        if (backend == "wasm" and path.suffix.casefold() in (".html", ".data")) or path.name in ("Info.plist", "PkgInfo"):
            result.append(path)
            continue
        with path.open("rb") as stream:
            if stream.read(4) in magic:
                result.append(path)
    return result


def _publish_symbols(source: Path, output: Path, cancel_check) -> tuple[Path, Path]:
    from deployment.artifacts import _output
    from deployment.signing import write_checksum
    destination, stream = _output(output, source.stem, source.suffix)
    try:
        with source.open("rb") as origin, stream:
            while block := origin.read(1024 * 1024):
                _check(cancel_check)
                stream.write(block)
        checksum = write_checksum(destination, cancel_check)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return destination, checksum


def run_platform_job(project: Path, qt_bin: Path, output: Path, *, options: BuildOptions, jobs: int = 1,
                     cancel_check=None, log=print) -> Path:
    """Build with a local SDK/native host and publish an independently named output."""
    started, external_cancel = time.monotonic(), cancel_check
    def check_job():
        _check(external_cancel)
        if options.total_timeout and time.monotonic() - started >= options.total_timeout:
            raise TimeoutError("The total build time limit was exceeded.")
    cancel_check = check_job
    project, qt_bin, output = Path(project).absolute(), Path(qt_bin).absolute(), Path(output).absolute()
    result = inspect_platform_environment(project, qt_bin, options)
    if not result["ok"]:
        raise ValueError("Platform preflight failed:\n" + "\n".join(result["issues"]))
    _check(cancel_check)
    if output.exists() and _redirect(output):
        raise ValueError("The output directory must not be a symbolic link.")
    output.mkdir(parents=True, exist_ok=True)
    output = output.resolve(strict=True)
    work = Path(tempfile.mkdtemp(prefix=".qt-platform-", dir=output))
    build, package = work / "build", work / "package"
    build.mkdir()
    package.mkdir()
    metadata = {"status": "building", "backend": options.backend, "host": result["host"], "project": str(project),
                "qt": str(qt_bin.parent), "options": options.to_dict(), "commands": [], "tools": result["tools"],
                "capabilities": result.get("capabilities", {}), "warnings": result.get("warnings", [])}
    def run(command, cwd=build, environment=None):
        stage_started = time.monotonic()
        def check_stage():
            cancel_check()
            if options.stage_timeout and time.monotonic() - stage_started >= options.stage_timeout:
                raise TimeoutError(f"The build stage time limit was exceeded: {Path(command[0]).name}")
        metadata["commands"].append([str(value) for value in command])
        return _run([str(value) for value in command], cwd, result["environment"] if environment is None else environment,
                    check_stage, log, options.idle_warning_seconds)
    preparation = {}
    symbol_output = symbol_checksum = published_package = None
    try:
        tools = result["tools"]
        if options.mode == "deploy":
            destination = package / project.name
            _safe_copy(project, destination, cancel_check)
            run([tools["macdeployqt"], destination, "-always-overwrite", "-verbose=1"])
        elif is_cmake_project(project):
            extra = validate_configure_arguments(options.cmake_arguments)
            query = build / ".cmake/api/v1/query/codemodel-v2"
            query.parent.mkdir(parents=True)
            query.touch()
            configure = [tools["cmake"], "-S", project.parent, "-B", build]
            if options.preset:
                configure.extend(("--preset", options.preset))
            elif "ninja" in tools:
                configure.extend(("-G", "Ninja", f"-DCMAKE_MAKE_PROGRAM={Path(tools['ninja']).as_posix()}"))
            configure.extend(extra)
            configure.extend((f"-DCMAKE_BUILD_TYPE={options.build_type()}", f"-DCMAKE_INSTALL_PREFIX={package.as_posix()}"))
            if "toolchain" in tools:
                configure.append(f"-DCMAKE_TOOLCHAIN_FILE={Path(tools['toolchain']).as_posix()}")
            elif not options.preset:
                prefixes = [qt_bin.parent.as_posix()]
                for value in _cache_values(extra, "CMAKE_PREFIX_PATH"):
                    prefixes.extend(part for part in value.split(";") if part and part not in prefixes)
                configure.append(f"-DCMAKE_PREFIX_PATH={';'.join(prefixes)}")
            for major in (5, 6):
                directory = qt_bin.parent / f"lib/cmake/Qt{major}"
                if (directory / f"Qt{major}Config.cmake").is_file():
                    configure.append(f"-DQt{major}_DIR={directory.as_posix()}")
                    break
            if "host_qt" in tools and options.backend in ("android", "wasm"):
                configure.append(f"-DQT_HOST_PATH={Path(tools['host_qt']).as_posix()}")
            for name in ("ANDROID_SDK_ROOT", "ANDROID_NDK_ROOT"):
                if name in result["environment"] and options.backend == "android":
                    configure.append(f"-D{name}={Path(result['environment'][name]).as_posix()}")
            run(configure)
            if not options.list_targets:
                targets = options.targets
                if options.backend == "android":
                    targets = tuple(name if name in ("apk", "aab") or name.endswith(("_make_apk", "_make_aab")) else name + "_make_apk" for name in targets) or ("apk",)
                command = [tools["cmake"], "--build", build, "--config", options.build_type(), "--parallel", str(max(1, int(jobs)))]
                if targets and targets != ("*",):
                    command.extend(("--target", *targets))
                run(command)
                if options.backend in ("linux", "macos"):
                    run([tools["cmake"], "--install", build, "--prefix", package, "--config", options.build_type()])
        else:
            from .qmake import _validate_arguments
            qmake = [tools["qmake"]]
            if "qtconf" in tools:
                qmake.extend(("-qtconf", tools["qtconf"]))
            configuration = "debug" if options.build_type() == "Debug" else "release"
            qmake.extend(("-r", "-o", "Makefile", project, *_validate_arguments(options.qmake_arguments), "-after",
                          "CONFIG-=debug_and_release", "CONFIG-=release", "CONFIG-=debug", f"CONFIG+={configuration}", f"DESTDIR={build.as_posix()}"))
            run(qmake)
            if not options.list_targets:
                targets = options.targets if options.targets != ("*",) else ()
                if options.backend == "android":
                    targets = targets or ("apk",)
                    if any(name not in ("apk", "aab") for name in targets):
                        raise ValueError("The Android qmake backend accepts apk or aab targets. Use CMake for per-application packaging targets.")
                run([tools["make"], "-f", "Makefile", f"-j{max(1, int(jobs))}", *targets])
                if options.backend in ("linux", "macos"):
                    run([tools["make"], "-f", "Makefile", "install", f"INSTALL_ROOT={package.as_posix()}"])
        if options.list_targets:
            available = _configured_targets(build)
            (package / "available-targets.json").write_text(json.dumps(available, ensure_ascii=False, indent=2), encoding="utf-8")
            metadata.update(status="configured", available_targets=available)
        else:
            _collect_outputs(build, package, options.backend, options, cancel_check)
            if options.backend == "macos" and options.mode != "deploy":
                macdeployqt = _find("macdeployqt", qt_bin, result["environment"])
                apps = [path for path in package.rglob("*.app") if not any(parent.suffix == ".app" for parent in path.relative_to(package).parents)]
                if apps and not macdeployqt:
                    raise FileNotFoundError("macdeployqt is required to deploy the installed .app bundles.")
                for app in apps:
                    run([macdeployqt, app, "-always-overwrite", "-verbose=1"])
            if options.backend == "linux":
                ldd = _find("ldd", qt_bin, result["environment"])
                if not ldd:
                    raise FileNotFoundError("ldd is required to verify the installed Linux runtime dependency layout.")
                clean = _linux_dependency_environment(result["environment"])
                for binary in package.rglob("*"):
                    if not binary.is_file() or binary.is_symlink():
                        continue
                    with binary.open("rb") as stream:
                        if stream.read(4) != b"\x7fELF":
                            continue
                    command = [str(ldd), str(binary)]
                    try:
                        text = run(command, package, clean)
                    except RuntimeError as exc:
                        if "not a dynamic executable" in str(exc) or "statically linked" in str(exc):
                            continue
                        raise
                    if "not found" in text or _linux_qt_outside(package, text):
                        raise ValueError("Installed Linux Qt dependencies are unresolved or still load from outside the package. Add the Qt deployment API to the project's install rules.")
            if options.exclude_patterns or options.archive_symbols:
                from deployment.artifacts import prepare_package
                preparation = prepare_package(package, options, protected_files=_protected_runtime_files(package, options.backend, cancel_check),
                                              cancel_check=cancel_check)
                metadata["preparation"] = {**preparation, "symbols": preparation["symbols"].name if preparation.get("symbols") else None}
                if preparation.get("symbols"):
                    symbol_output, symbol_checksum = _publish_symbols(preparation["symbols"], output, cancel_check)
                    metadata["preparation"]["symbols"] = symbol_output.name
            metadata["status"] = "built"
        _report(package, metadata, cancel_check)
        name = options.package_name or (project.stem if project.suffix != ".txt" else project.parent.name)
        published = _publish(package, output, name + "-" + options.backend)
        published_package = published
        if symbol_output:
            log(f"Symbols archived at {symbol_output}.")
        if options.output_format == "zip":
            from deployment.artifacts import create_artifact
            # Native packages contain framework/shared-library links. Preserve
            # those links and POSIX executable bits in their ZIP representation.
            if options.backend in ("macos", "linux"):
                for number in range(1, 100001):
                    archive = published.with_name(published.name + ("" if number == 1 else f"-{number}") + ".zip")
                    try:
                        stream = archive.open("xb")
                        break
                    except FileExistsError:
                        continue
                else:
                    raise FileExistsError("Too many existing platform archive names.")
                try:
                    with stream, zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as target:
                        for parent, directories, names in os.walk(published, followlinks=False):
                            for filename in names + [name for name in directories if (Path(parent) / name).is_symlink()]:
                                _check(cancel_check)
                                source = Path(parent) / filename
                                relative = source.relative_to(published).as_posix()
                                if source.is_symlink():
                                    info = zipfile.ZipInfo(relative)
                                    info.create_system = 3
                                    info.external_attr = (stat.S_IFLNK | 0o777) << 16
                                    target.writestr(info, os.readlink(source))
                                else:
                                    target.write(source, relative)
                except BaseException:
                    archive.unlink(missing_ok=True)
                    raise
                published = archive
            else:
                published = create_artifact(published, format="zip", cancel_check=cancel_check)
        shutil.rmtree(work)
        return published
    except BaseException as exc:
        if published_package is None:
            for created in (symbol_output, symbol_checksum):
                if created:
                    created.unlink(missing_ok=True)
        metadata.update(status="failed", error=str(exc))
        try:
            _report(work, metadata)
        except (OSError, ValueError):
            pass
        if options.keep_failed:
            log(f"Platform build files retained at {work}.")
        else:
            shutil.rmtree(work)
        raise
