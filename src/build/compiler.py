# Qt Package Tool - A PyQt6-based application
# Copyright (c) 2025 NCFXZ
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

import filecmp
import os
import re
import shutil
import tempfile
import time
from collections import deque
from dataclasses import replace
from enum import Enum
from itertools import count
from pathlib import Path
from threading import Event

import winerror
from loguru import logger
from PyQt6.QtCore import QObject, QTimer, pyqtSignal, pyqtSlot

from build.process import BuildProcess
from build import cmake, qmake, qml
from build.cmake import CMAKE_BUILD_DIR, CMAKE_PACKAGE_DIR, is_cmake_project
from build.paths import deployment_path, entry_status, remove_readonly, resource_source
from build.qmake import is_qmake_intermediate
from build.qml import QML_SOURCE_COPY
from build.options import BuildOptions
from app.localization import tr, error_text
from app.task_logs import TaskLog
from deployment.qt_dependencies import QML_MODULE, QT_LIBRARY, QT_PLUGIN, qt_core_binary, qt_debug_runtime, qt_major_version, runtime_binary
from deployment.runtime_dependencies import check_qml_modules, qml_runtime_dirs, read_qml_modules, validate_startup_libraries
from toolchains.discovery import MSVC, Toolchain, find_build_tool, msvc_environment_command, parse_msvc_environment
from toolchains.models import CLANG_CL
from toolchains.capabilities import inspect_kit
from build.preflight import preflight
from deployment.diagnostics import check_special_modules, resolve_third_party
from deployment.reports import write_report, redact_metadata, sanitize_text
from deployment.redaction_stream import RedactedLines
from deployment.artifacts import create_artifact, prepare_package
from deployment.smoke import run_smoke


BUILD_STOPPED_MESSAGE = "Build stopped by user."
# Compiler, linker, make, Ninja and CMake error lines; "-Werror" and "0 errors" are not errors.
ERROR_LINE = re.compile(
    r"(?:^|[\s:(])(?:fatal )?error(?: [A-Z]+\d+)?\s*:|\*\*\*.*\bError \d+|^FAILED:|^CMake Error|^\[Error\]",
    re.IGNORECASE | re.MULTILINE,
)


class BuildPhase(Enum):
    PREPARING = "Preparing build"
    COMPILING = "Compiling project"
    DEPLOYING = "Deploying dependencies and files"
    VALIDATING = "Validating package"
    PUBLISHING = "Publishing package"


class Stage(Enum):
    """Steps of one build. The values are shown in the build log."""

    PREPARATION = "Build preparation"
    QMAKE = "qmake"
    CMAKE_CONFIGURE = "CMake configure"
    CMAKE_INSTALL = "CMake install"
    BUILD = "build"
    QT_STAGING = "Qt dependency staging"
    DEPLOY = "windeployqt"
    RESOURCE_COPY = "Resource copy"
    QML_CHECK = "QML dependency check"
    QML_SOURCE_CHECK = "QML source import check"
    VALIDATION = "Package validation"
    PUBLISHING = "Publishing"


class BuildCancelled(Exception):
    pass


def is_error_line(text: str) -> bool:
    return ERROR_LINE.search(text) is not None


class QtCompiler(QObject):
    output_signal = pyqtSignal(str)  # Output information
    progress_signal = pyqtSignal(object)  # BuildPhase
    finished_signal = pyqtSignal(Path)  # Compilation finished
    error_signal = pyqtSignal(str)  # Compilation error
    targets_signal = pyqtSignal(object)
    inspection_finished_signal = pyqtSignal()

    def __init__(self):
        """
        Initialize the QtCompiler class.
        """
        super().__init__()
        self.process = BuildProcess(self)
        self._stage = None
        self._cancel_event = Event()
        self._shutting_down = False
        self._environment = {}

        self.output_path = ""
        self.qt_bin = ""
        self.compiler = None
        self.project_file = ""
        self.external_sources = []
        self._qml_import_paths = []
        self._resource_collections = []
        self._qml_resource_sources = set()
        self._qml_source_list = None
        self._manual_qml_file = None
        self._qml_runtime = None
        self._qml_plugins = set()
        self._qml_scan_output = []
        self._qml_scan_diagnostics = []
        self._optional_qml_imports = set()
        self._msvc_env_output = []
        self._msvc_vcvars = None
        self._artifact = None
        self._build_root = None
        self._publication_dir = None
        self._cmake = None
        self._cmake_target = ""
        self._cmake_targets = []
        self.is_release = False
        self._need_clean = False
        self.jobs = 8
        self.options = BuildOptions()
        self._enhanced = False
        self._capabilities = None
        self._executables = []
        self._project_binaries = []
        self._project_library_names = set()
        self._prepared_symbols = None
        self._commands = []
        self._diagnostics = []
        self._log_tail = deque(maxlen=2000)
        self._output_lines = {False: RedactedLines(), True: RedactedLines()}
        self._sources = {}
        self.artifact_path = None
        self._stage_started = self._last_output = time.monotonic()
        self._build_started = self._stage_started
        self._deadline_stage = None
        self._deadline_since = self._stage_started
        self.task_log = None
        self._task_log_warned = False
        self.output_signal.connect(self._record_output)
        self._idle_warned = False
        self._activity_timer = QTimer(self)
        self._activity_timer.setInterval(1000)
        self._activity_timer.timeout.connect(self._check_activity)

        self.process.output.connect(self.handle_output)
        self.process.finished.connect(self.process_finished)
        self.process.failed.connect(self.process_failed)

    @pyqtSlot(tuple, object)
    def start_build(self, args: tuple, cancel_event: Event) -> None:
        self.compile_qt_project(*args, cancel_event=cancel_event)

    def compile_qt_project(
        self,
        project_file: str,
        qt_bin: str,
        compiler: Toolchain,
        output_path: str,
        external_sources: list[dict],
        is_release: bool,
        need_clean: bool,
        jobs: int = os.cpu_count() or 8,
        options: BuildOptions | dict | None = None,
        *,
        cancel_event: Event | None = None,
    ) -> None:
        """
        Build a qmake or CMake Qt project with MinGW or MSVC and deploy it.
        """
        if self._stage is not None:
            raise RuntimeError("A build is already running.")

        self._stage = Stage.PREPARATION
        self._build_started = time.monotonic()
        self._deadline_stage = None
        self._deadline_since = self._build_started
        self._timeout_error = None
        self.task_log = TaskLog()
        self._task_log_warned = False
        self._cancel_event = cancel_event if cancel_event is not None else Event()
        try:
            self._check_cancelled()
            self.progress_signal.emit(BuildPhase.PREPARING)
            self.output_path = str(Path(output_path).resolve())
            self.qt_bin = str(Path(qt_bin).resolve())
            self.compiler = compiler
            self._enhanced = options is not None
            self.options = options if isinstance(options, BuildOptions) else BuildOptions.from_dict(options or {})
            project = Path(project_file).resolve(strict=True)
            if not project.is_file() or not (
                project.suffix.casefold() == ".pro" or is_cmake_project(project)
                or (self.options.mode == "deploy" and project.suffix.casefold() == ".exe")
            ):
                raise ValueError(f"Select an existing .pro or CMakeLists.txt file: {project}")
            self.project_file = str(project)
            self.external_sources = external_sources
            self.is_release = self.options.configuration != "Debug" if self.options.configuration else is_release
            self._need_clean = need_clean
            self._artifact = None
            self._publication_dir = None
            self._cmake = None
            self._cmake_target = ""
            self._cmake_targets = []
            self._qml_import_paths.clear()
            self._resource_collections.clear()
            self._qml_resource_sources.clear()
            self._qml_source_list = None
            self._manual_qml_file = None
            self._executables = []
            self._project_binaries = []
            self._project_library_names = set()
            self._prepared_symbols = None
            self._qmake_multiple = False
            self._commands = []
            self._sources = {}
            self.artifact_path = None
            self._diagnostics = []
            self._log_tail.clear()
            self._output_lines = {False: RedactedLines(), True: RedactedLines()}
            self._capabilities = inspect_kit(Path(self.qt_bin)) if self._enhanced else None
            self._msvc_env_output.clear()
            self._msvc_vcvars = None
            self.jobs = int(max(1, jobs))

            output_root = Path(self.output_path)
            if self._enhanced:
                report = preflight(project, Path(self.qt_bin), compiler, output_root,
                                   options=self.options, external_sources=external_sources)
                self.output_signal.emit(report.format_text(tr) + "\n")
                self._diagnostics.extend(report.to_dict().get("issues", []))
                if not report.ok:
                    raise ValueError(report.format_text(tr))
            output_root.mkdir(parents=True, exist_ok=True)
            self._build_root = Path(tempfile.mkdtemp(prefix=".qt-build-", dir=output_root))
            for entry in external_sources:
                self._check_cancelled()
                source = self._resource_source(entry)
                self._deployment_path(self._build_root, entry["Destination"])
                if entry.get("Type") in (QT_LIBRARY, QT_PLUGIN, QML_MODULE) and not source.is_relative_to(
                    Path(self.qt_bin).parent
                ):
                    raise ValueError(f"Qt dependency is outside the selected kit: {source}")
                if source.is_dir() and self._build_root.is_relative_to(source):
                    raise ValueError(f"Resource source contains the build directory: {source}")
            logger.info(
                f"project_file: {project_file}, output_path: {output_path}, qt_bin: {qt_bin}, compiler: {compiler}, external_sources: {external_sources}, is_release: {is_release}, need_clean: {need_clean}"
            )
            if self.options.mode == "deploy":
                self._environment = self._build_environment()
                self._stage_existing_executable(project)
                self._advance(Stage.BUILD)
            elif self.compiler.kind in (MSVC, CLANG_CL):
                base_env = os.environ.copy()
                base_env.pop("QMAKESPEC", None)
                self._environment = base_env
                cmd, command, vcvars = msvc_environment_command(self.compiler)
                self._msvc_vcvars = vcvars
                self._start_process(
                    Stage.PREPARATION,
                    cmd,
                    [],
                    message=tr("Setting up the MSVC environment...") + "\n",
                    cmdline=command,
                )
            else:
                self._environment = self._build_environment()
                self._check_cancelled()
                self._start_configure(project)
        except BuildCancelled as exc:
            self._finish(error=str(exc))
        except Exception as exc:
            self._finish(error=self._stage_error(exc))

    def _start_configure(self, project: Path) -> None:
        if is_cmake_project(project):
            self._start_cmake_configure(project)
        else:
            self._start_qmake(project)

    def _stage_existing_executable(self, executable: Path) -> None:
        package = self._deployment_path(self._build_root, CMAKE_PACKAGE_DIR)
        package.mkdir()
        self._copy_resource_file(executable, package / executable.name)
        for filename in ("qt.conf", "qt6.conf"):
            config = executable.parent / filename
            if config.is_file():
                self._copy_resource_file(config, package / filename)
        self._executables = [package / executable.name]
        # Additional named executables are resolved beside the selected program.
        for name in self.options.targets:
            extra = self._deployment_path(executable.parent, name)
            if extra == executable:
                continue
            if extra.suffix.casefold() != ".exe" or not extra.is_file():
                raise ValueError(f"Select an existing companion executable: {name}")
            target = self._deployment_path(package, extra.name)
            self._copy_resource_file(extra, target)
            self._executables.append(target)
        self._artifact = Path(CMAKE_PACKAGE_DIR) / executable.name
        self._publication_dir = Path(self.output_path) / ("release" if self.is_release else "debug")

    def _check_activity(self) -> None:
        if self._stage is None or not self.process.running:
            return
        now = time.monotonic()
        timed_out = ((self.options.total_timeout and now - self._build_started >= self.options.total_timeout)
                     or (self.options.stage_timeout and now - self._stage_started >= self.options.stage_timeout))
        if timed_out:
            self._timeout_error = tr("The build exceeded its configured time limit.")
            self.process.terminate()
            return
        idle = time.monotonic() - self._last_output
        threshold = self.options.idle_warning_seconds
        if threshold and idle >= threshold and not self._idle_warned:
            self._idle_warned = True
            self.output_signal.emit(tr("No new output for {seconds} seconds; the process is still running. You can keep waiting or stop packaging.").format(seconds=int(idle)) + "\n")

    def _report_metadata(self, package: Path | None = None) -> dict:
        sources = {}
        if package is not None:
            for destination, source in self._sources.items():
                if destination.is_relative_to(package):
                    sources[destination.relative_to(package).as_posix()] = str(source)
        return {
            "project": self.project_file, "qt_bin": self.qt_bin,
            "kit": self._capabilities.to_dict() if self._capabilities else {},
            "compiler": {"kind": self.compiler.kind, "arch": self.compiler.arch,
                         "directory": str(self.compiler.directory)} if self.compiler else None,
            "options": self.options.to_dict(), "commands": self._commands,
            "log_tail": list(self._log_tail),
            "task_log": str(self.task_log.path) if self.task_log and self.task_log.path else None,
            "task_log_complete": bool(self.task_log and not self.task_log.failed),
            "environment": {name: value for name, value in self._environment.items()
                            if name.upper() in ("PATH", "INCLUDE", "LIB", "LIBPATH", "QML_IMPORT_PATH", "QML2_IMPORT_PATH")},
            "external_sources": self.external_sources,
            "sources": sources,
            "limitations": ["A developer-machine smoke test is not clean-machine or functional acceptance."],
        }

    def _finalize_environment(self, environment: dict[str, str]) -> dict[str, str]:
        if self.compiler is None:
            tools = (self.qt_bin,)
        elif self.compiler.kind in (MSVC, CLANG_CL):
            tools = ((str(Path(self.compiler.executable).parent), self.qt_bin)
                     if self.compiler.kind == CLANG_CL and self.compiler.executable else (self.qt_bin,))
            # Isolate MSVC's resident PDB server to this build to avoid cross-build interference.
            if self._build_root is not None:
                environment["_MSPDBSRV_ENDPOINT_"] = f"QtPackageTool-{os.getpid()}-{self._build_root.name}"
        else:
            tools = (str(self.compiler.directory), self.qt_bin)
        path_name = next((name for name in environment if name.casefold() == "path"), "PATH")
        environment[path_name] = os.pathsep.join(filter(None, (*tools, environment.get(path_name))))
        return environment

    def _build_environment(self) -> dict[str, str]:
        environment = os.environ.copy()
        # Use the selected Qt kit's default spec.
        environment.pop("QMAKESPEC", None)
        return self._finalize_environment(environment)

    def _environment_path(self) -> str:
        return next((value for name, value in self._environment.items() if name.casefold() == "path"), "")

    def _build_tool(self, name: str, *tool_dirs: str) -> Path | None:
        return find_build_tool(name, Path(self.qt_bin), tool_dirs, self._environment_path())

    def _make_command(self) -> tuple[Path, list[str]]:
        """Return the make tool and its parallel-job arguments for the selected compiler."""
        if self.compiler.kind not in (MSVC, CLANG_CL):
            return self.compiler.directory / "mingw32-make.exe", [f"-j{self.jobs}"]
        jom = self._build_tool("jom.exe", "QtCreator/bin/jom", "QtCreator/bin")
        if jom is not None:
            return jom, [f"-j{self.jobs}", "/NOLOGO"]
        nmake = self._build_tool("nmake.exe")
        if nmake is None:
            raise FileNotFoundError("nmake.exe was not found in the MSVC environment.")
        return nmake, ["/NOLOGO"]

    def _start_qmake(self, project: Path) -> None:
        args = qmake.configure_arguments(project, self._build_root, self.is_release, options=self.options,
                                        qt_major=self._capabilities.major if self._capabilities else None)
        if self.compiler.kind == CLANG_CL:
            spec = Path(self.qt_bin).parent / "mkspecs" / "win32-clang-msvc"
            if not spec.is_dir():
                raise ValueError("This Qt kit does not provide the win32-clang-msvc qmake specification; use CMake or a matching Clang Qt kit.")
            args = ["-spec", "win32-clang-msvc", *args]
        self._start_process(Stage.QMAKE, Path(self.qt_bin) / "qmake.exe", args)

    def _start_cmake_configure(self, project: Path) -> None:
        self._cmake = self._build_tool("cmake.exe", "CMake_64/bin", "CMake_32/bin")
        if self._cmake is None:
            raise FileNotFoundError("cmake.exe was not found. Install CMake with the Qt Maintenance Tool or add it to PATH.")
        build_dir = self._deployment_path(self._build_root, CMAKE_BUILD_DIR)
        ninja = self._build_tool("ninja.exe", "Ninja")
        if ninja is not None:
            path_name = next((name for name in self._environment if name.casefold() == "path"), "PATH")
            self._environment[path_name] = os.pathsep.join((str(ninja.parent), self._environment.get(path_name, "")))
        args = cmake.configure_arguments(
            project, build_dir, Path(self.qt_bin), self.compiler, self.is_release, ninja, options=self.options
        )
        self._start_process(Stage.CMAKE_CONFIGURE, self._cmake, args)

    _cmake_relative_path = staticmethod(cmake.relative_path)

    _cmake_artifact_path = staticmethod(cmake.artifact_path)

    def _read_cmake_codemodel(self) -> tuple[Path, list[Path], list[Path]]:
        build_dir = self._deployment_path(self._build_root, CMAKE_BUILD_DIR)
        targets = cmake.read_codemodel(build_dir, self.is_release, options=self.options)
        self._cmake_target = targets.target
        self._cmake_targets = targets.build_targets
        self._executables = list(targets.executables.values())
        self._project_library_names = {path.name.casefold() for path in (*targets.shared_libraries, *targets.module_libraries)}
        if len({path.name.casefold() for path in self._executables}) != len(self._executables):
            raise ValueError("Selected executable filenames must be unique in a shared Windows deployment directory.")
        return targets.executable, targets.shared_libraries, targets.module_libraries

    def _stage_cmake_package(self) -> Path:
        """Copy the built executable and the project's DLLs into a clean package folder."""
        cmake_build_dir = self._deployment_path(self._build_root, CMAKE_BUILD_DIR)
        executable, shared_libraries, module_libraries = self._read_cmake_codemodel()
        if not executable.is_file():
            raise FileNotFoundError(f"Executable not found: {executable}")
        package = self._deployment_path(self._build_root, CMAKE_PACKAGE_DIR)
        package.mkdir()
        self._copy_resource_file(executable, self._deployment_path(package, executable.name))
        staged = [package / executable.name]
        for extra in self._executables:
            if extra == executable:
                continue
            if not extra.is_file():
                raise FileNotFoundError(f"Executable not found: {extra}")
            destination = self._deployment_path(package, extra.name)
            self._copy_resource_file(extra, destination)
            staged.append(destination)
        self._executables = staged
        self._project_binaries.extend(staged)
        for binary in shared_libraries:
            if binary.is_file():
                self._copy_resource_file(binary, self._deployment_path(package, binary.name))
                self._project_binaries.append(package / binary.name)
        for binary in module_libraries:
            if not binary.is_file() or (binary.parent / "qmldir").is_file():
                continue
            # Keep plugin folders where they are relative to the executable.
            base = next(
                (root for root in (executable.parent, cmake_build_dir) if binary.is_relative_to(root)), None
            )
            if base is None:
                raise ValueError(f"Module library is outside the build and executable folders: {binary}")
            destination = self._deployment_path(package, binary.relative_to(base).as_posix())
            destination.parent.mkdir(parents=True, exist_ok=True)
            self._copy_resource_file(binary, destination)
            self._project_binaries.append(destination)
        self._qml_import_paths = [str(cmake_build_dir)]
        self._resource_collections = []
        self._publication_dir = self._deployment_path(
            Path(self.output_path), "release" if self.is_release else "debug"
        )
        return Path(CMAKE_PACKAGE_DIR) / executable.name

    def _stage_error(self, error) -> str:
        return tr("{stage} failed: {error}").format(stage=tr(self._stage.value), error=error_text(error))

    def _start_process(
        self,
        stage: Stage,
        program: Path,
        args: list[str],
        message: str | None = None,
        *,
        cmdline: str | None = None,
    ) -> None:
        self._check_cancelled()
        self._stage = stage
        resolved = program.resolve()
        if resolved.parent != program.parent.resolve():
            raise ValueError(f"Build tool is outside the selected installation: {program}")
        program = resolved
        if not program.is_file():
            raise FileNotFoundError(f"{program.name} not found: {program}")
        logger.info(f"Running: {program} {redact_metadata(args)}")
        self._commands.append({"stage": stage.value, "program": str(program), "arguments": list(args)})
        self._stage_started = self._last_output = time.monotonic()
        self._idle_warned = False
        self._activity_timer.start()
        self.output_signal.emit(message or tr("Running {stage}...").format(stage=tr(stage.value)) + "\n")
        try:
            kwargs = {"encoding": "mbcs" if stage in (Stage.QMAKE, Stage.BUILD) else "utf-8"}
            if cmdline is not None:
                kwargs["cmdline"] = cmdline
            self.process.start(program, args, str(self._build_root), self._environment, **kwargs)
        except Exception as exc:
            raise RuntimeError(f"could not start {program.name}: {exc}") from exc

    @pyqtSlot(str, bool)
    def handle_output(self, text: str, is_stderr: bool) -> None:
        self._last_output = time.monotonic()
        self._idle_warned = False
        if self._stage == Stage.PREPARATION:
            if not is_stderr:
                self._msvc_env_output.append(text)
                return
        if self._stage in (Stage.QML_CHECK, Stage.QML_SOURCE_CHECK):
            if not is_stderr:
                self._qml_scan_output.append(text)
                return
            self._qml_scan_diagnostics.append(text)
        self._emit_process_output(self._output_lines[is_stderr].feed(text), is_stderr)

    def _emit_process_output(self, text: str, is_stderr: bool) -> None:
        self._log_tail.extend(text.splitlines())
        for line in text.splitlines(keepends=True):
            stripped = line.strip()
            if is_stderr:
                if is_error_line(line):
                    logger.error(f"Compiler error: {stripped}")
                else:
                    logger.warning(stripped)
            else:
                logger.info(f"Compiler output: {stripped}")
            self.output_signal.emit(line)

    _read_qmake_file = staticmethod(qmake.read_qmake_file)

    def _makefile_target(self) -> tuple[Path, Path]:
        targets = qmake.read_targets(self._build_root, Path(self.output_path), self.is_release, options=self.options)
        target = targets[0]
        self._executables = [self._build_root / item.artifact for item in targets]
        self._qmake_multiple = self._enhanced or len(targets) > 1 or target.makefile.parent != self._build_root
        def project_paths(item, values):
            base = item.project_file.parent if item.project_file else Path(self.project_file).parent
            return [str(Path(path) if Path(path).is_absolute() else base / path) for path in values]
        self._qml_import_paths = list(dict.fromkeys(path for item in targets for path in project_paths(item, item.import_paths)))
        self._resource_collections = list(dict.fromkeys(path for item in targets for path in project_paths(item, item.resource_collections)))
        self._publication_dir = target.publication_dir
        return (self._build_root / "Makefile" if self._qmake_multiple else target.makefile), target.artifact

    @pyqtSlot(object)
    def process_finished(self, exit_code: int) -> None:
        stage = self._stage
        if stage is None:
            return
        for stderr, redactor in self._output_lines.items():
            self._emit_process_output(redactor.feed("", final=True), stderr)
        if self._cancel_event.is_set():
            self._finish(error=BUILD_STOPPED_MESSAGE)
            return
        if getattr(self, "_timeout_error", None):
            self._finish(error=self._timeout_error)
            return
        if exit_code:
            self._finish(error=tr("{stage} failed: exit code {code}").format(stage=tr(stage.value), code=exit_code))
            return
        if self._commands:
            self._commands[-1]["seconds"] = round(time.monotonic() - self._stage_started, 3)

        try:
            self._advance(stage)
        except BuildCancelled as exc:
            self._finish(error=str(exc))
        except Exception as exc:
            self._finish(error=self._stage_error(exc))

    @pyqtSlot(str)
    def process_failed(self, message: str) -> None:
        if self._stage is not None:
            retained = tr("Build files retained at {path}.").format(path=self._build_root)
            self._finish(error=f"{self._stage_error(message)}\n{retained}", cleanup=False)

    def _advance(self, stage: Stage) -> None:
        """Start the step that follows a finished build tool."""
        self._check_cancelled()
        if stage == Stage.PREPARATION:
            configured = parse_msvc_environment("".join(self._msvc_env_output), self._msvc_vcvars)
            self._msvc_env_output.clear()
            self._environment = self._finalize_environment(configured)
            self._start_configure(Path(self.project_file))
            return
        if stage == Stage.QMAKE:
            if self.options.list_targets:
                targets = qmake.read_targets(self._build_root, Path(self.output_path), self.is_release,
                                             options=replace(self.options, targets=()))
                self.targets_signal.emit({item.name or item.artifact.stem: str(item.artifact) for item in targets})
                self._finish_inspection()
                return
            makefile, self._artifact = self._makefile_target()
            make_tool, make_args = self._make_command()
            self.progress_signal.emit(BuildPhase.COMPILING)
            self._start_process(Stage.BUILD, make_tool, ["-f", makefile.name, *make_args])
            return
        if stage == Stage.CMAKE_CONFIGURE:
            if self.options.list_targets:
                self.targets_signal.emit({name: str(path) for name, path in cmake.list_targets(
                    self._build_root / CMAKE_BUILD_DIR, self.is_release, options=self.options).items()})
                self._finish_inspection()
                return
            self._read_cmake_codemodel()
            self.progress_signal.emit(BuildPhase.COMPILING)
            build_dir = self._deployment_path(self._build_root, CMAKE_BUILD_DIR)
            args = ["--build", str(build_dir), "--target", *self._cmake_targets, "--parallel", str(self.jobs)]
            if self._enhanced:
                args.extend(("--config", self.options.configuration or ("Release" if self.is_release else "Debug")))
            self._start_process(
                Stage.BUILD, self._cmake,
                args,
            )
            return

        if stage == Stage.BUILD and self._cmake is not None:
            if self.options.install:
                package = self._deployment_path(self._build_root, CMAKE_PACKAGE_DIR)
                self._start_process(Stage.CMAKE_INSTALL, self._cmake,
                    ["--install", str(self._build_root / CMAKE_BUILD_DIR), "--prefix", str(package),
                     "--config", self.options.configuration or ("Release" if self.is_release else "Debug")])
                return
            self._artifact = self._stage_cmake_package()
        if stage == Stage.CMAKE_INSTALL:
            package = self._deployment_path(self._build_root, CMAKE_PACKAGE_DIR)
            names = [path.name.casefold() for path in self._executables]
            installed = {}
            for path in package.rglob("*"):
                name = path.name.casefold()
                if path.is_file() and path.suffix.casefold() == ".exe" and name in names:
                    if name in installed:
                        raise ValueError(tr("The install rules produced ambiguous executable names: {name}").format(name=path.name))
                    installed[name] = path
            missing = set(names) - installed.keys()
            if missing:
                raise ValueError(f"The CMake install rules did not install selected executables: {', '.join(sorted(missing))}")
            self._executables = [installed[name] for name in names if name in installed]
            self._project_binaries.extend(path for path in package.rglob("*") if path.is_file()
                                          and path.name.casefold() in self._project_library_names)
            if not self._executables:
                raise ValueError("The CMake install rules did not install the selected executable targets.")
            roots = {path.parent for path in self._executables}
            if len(roots) != 1:
                raise ValueError("Selected installed executables must share one runtime directory.")
            self._artifact = self._executables[0].relative_to(self._build_root)
            self._publication_dir = Path(self.output_path) / ("release" if self.is_release else "debug")
            self._qml_import_paths = [str(self._build_root / CMAKE_BUILD_DIR)]
            stage = Stage.BUILD
        if stage == Stage.BUILD and self._cmake is None and getattr(self, "_qmake_multiple", False) and self.options.mode != "deploy":
            self._stage_qmake_package()
        exe_path = self._deployment_path(self._build_root, self._artifact.as_posix())
        build_dir = exe_path.parent
        package_root = self._build_root / CMAKE_PACKAGE_DIR if self.options.install else build_dir
        if stage == Stage.BUILD:
            if not exe_path.is_file():
                raise FileNotFoundError(f"Executable not found: {exe_path}")
            self.progress_signal.emit(BuildPhase.DEPLOYING)
            project_dir = Path(self.project_file).parent
            self._qml_resource_sources = self._read_qml_resource_sources(project_dir)
            if (self.options.install and any(build_dir.glob("Qt*Core*.dll"))
                and (not any(build_dir.glob("Qt*Gui*.dll")) or any(package_root.rglob("qwindows*.dll")))
                and not self.options.qml_source
                and not any(entry.get("Type") in (QT_LIBRARY, QT_PLUGIN, QML_MODULE) for entry in self.external_sources)):
                # Respect Qt's deployment scripts and qt.conf layout when the
                # project's install step already collected its Qt runtime.
                self._advance(Stage.DEPLOY)
                return
            args = self._prepare_manual_dependencies(exe_path)
            if self._enhanced and self._capabilities and self._capabilities.major >= 5 and self._capabilities.linkage != "static":
                from build.deploy_options import deployment_arguments
                args = [*deployment_arguments(Path(self.qt_bin), self.options, cancel_check=self._check_cancelled), *args]
                if self.compiler and self.compiler.kind in (MSVC, CLANG_CL):
                    args.insert(0, "--no-compiler-runtime")
            if len(self._executables) > 1:
                args.extend(str(path) for path in self._executables if path != exe_path)
            qml_dirs = [self._copy_qml_sources(project_dir)]
            if self._manual_qml_file is not None:
                qml_dirs.append(self._manual_qml_file.parent)
            for directory in filter(None, qml_dirs):
                args.extend(("--qmldir", str(directory)))
            for directory in self._qml_import_dirs(project_dir):
                args.extend(("--qmlimport", directory))
            if self._capabilities and (self._capabilities.linkage == "static" or self._capabilities.major == 4):
                from deployment.legacy import deploy_legacy
                self._diagnostics.extend(deploy_legacy(build_dir, Path(self.qt_bin), static=self._capabilities.linkage == "static",
                              configuration=self.options.configuration or ("Release" if self.is_release else "Debug"),
                              check_cancelled=self._check_cancelled) or [])
                self._advance(Stage.DEPLOY)
            else:
                self._start_process(Stage.DEPLOY, Path(self.qt_bin) / "windeployqt.exe", args)
            return

        if stage == Stage.DEPLOY:
            source_copy = self._deployment_path(self._build_root, QML_SOURCE_COPY)
            if source_copy.is_dir():
                shutil.rmtree(source_copy, onerror=self._remove_readonly)
            external_files = [
                item for item in self.external_sources
                if item.get("Type") not in (QT_LIBRARY, QT_PLUGIN, QML_MODULE)
            ]
            if external_files:
                self._stage = Stage.RESOURCE_COPY
                self.output_signal.emit(tr("Copying external sources...") + "\n")
                self.copy_sources_to_output(external_files, str(package_root))

            self.progress_signal.emit(BuildPhase.VALIDATING)
            suffixes = ("", "d") if self.is_release else ("d", "")
            self._qml_runtime = next(
                (
                    (major, bool(suffix))
                    for major in (6, 5)
                    for suffix in suffixes
                    if (build_dir / f"Qt{major}Qml{suffix}.dll").is_file()
                ),
                None,
            )
            if self._qml_runtime:
                self._start_qml_check(build_dir)
                return
            if self._manual_qml_file is not None:
                raise ValueError("The QML runtime required by the selected modules was not deployed.")

        if stage in (Stage.QML_CHECK, Stage.QML_SOURCE_CHECK):
            for diagnostic in "".join(self._qml_scan_diagnostics).splitlines():
                if diagnostic.startswith("Cannot open input file ") or re.match(
                    r".+\.(?:qml|m?js):\d+:", diagnostic, flags=re.IGNORECASE
                ):
                    raise ValueError(f"Could not read QML source ({diagnostic})")
            self._qml_scan_diagnostics.clear()
            modules = read_qml_modules("".join(self._qml_scan_output))
            self._qml_scan_output.clear()
            if stage == Stage.QML_CHECK:
                self._optional_qml_imports, self._qml_plugins = check_qml_modules(
                    modules, package_root, self._qml_runtime[1], self._check_cancelled
                )
                if self._optional_qml_imports:
                    self._start_qml_check(build_dir, source_only=True)
                    return
            else:
                missing = self._optional_qml_imports & {module["name"] for module in modules}
                if missing:
                    raise ValueError(f"Required QML modules are unavailable: {', '.join(sorted(missing))}")
            self._deployment_path(self._build_root, ".qt-qml-check.qrc").unlink(missing_ok=True)
            if self._manual_qml_file is not None:
                self._manual_qml_file.unlink()
                self._manual_qml_file.parent.rmdir()

        self._stage = Stage.VALIDATION
        if self._enhanced:
            from deployment.runtimes import prepare_runtime
            self._diagnostics.extend(prepare_runtime(build_dir, Path(self.qt_bin), self.compiler, self.options,
                self.options.configuration or ("Release" if self.is_release else "Debug"), self._check_cancelled))
            prepared = prepare_package(package_root, self.options,
                protected_files=(*self._executables, *self._qml_plugins),
                project_files=tuple(dict.fromkeys((*self._executables, *self._project_binaries))),
                cancel_check=self._check_cancelled)
            self._prepared_symbols = prepared["symbols"]
            self._diagnostics.extend(prepared["diagnostics"])
            search = [Path(path) for path in self.options.dependency_paths]
            if self.options.mode == "deploy":
                search.insert(0, Path(self.project_file).parent)
            self._diagnostics.extend(resolve_third_party(package_root, search, qt_bin=Path(self.qt_bin),
                cancel_check=self._check_cancelled, runtime_directory=build_dir,
                required_binaries=(*self._qml_plugins, *(self._deployment_path(build_dir, entry["Destination"])
                    for entry in self.external_sources if entry.get("Type") in (QT_LIBRARY, QT_PLUGIN)))))
            self._diagnostics.extend(check_special_modules(build_dir, Path(self.qt_bin),
                configuration=self.options.configuration or ("Release" if self.is_release else "Debug"),
                **({"package_root": package_root} if self.options.install else {})))
            problems = [item["message"] for item in self._diagnostics if item.get("severity") == "error"]
            if problems:
                raise ValueError("\n".join(problems))
        selected_libraries = (
            self._deployment_path(build_dir, entry["Destination"])
            for entry in self.external_sources if entry.get("Type") in (QT_LIBRARY, QT_PLUGIN)
        )
        validate_startup_libraries(
            exe_path, self._check_cancelled, sorted(self._qml_plugins), selected_libraries,
            **({"package_root": package_root} if self.options.install else {})
        )
        if self._enhanced:
            for extra in self._executables:
                if extra != exe_path:
                    validate_startup_libraries(extra, self._check_cancelled,
                                              **({"package_root": package_root} if self.options.install else {}))
            if self.options.smoke_test:
                for binary in self._executables or [exe_path]:
                    result = run_smoke(binary, arguments=self.options.smoke_arguments,
                                       timeout=self.options.smoke_timeout, cancel_check=self._check_cancelled,
                                       working_directory=Path(self.options.smoke_working_directory) if self.options.smoke_working_directory else None)
                    self._check_cancelled()
                    self._diagnostics.append({"code": "smoke", "message": str(result), "result": result})
                    if result["status"] in ("failed", "cancelled"):
                        raise ValueError(f"Smoke test failed for {binary.name}: {result}")
        if build_dir == self._build_root:
            if self._need_clean:
                self.clean_build_files(".qt-intermediates")
                for entry in list(build_dir.iterdir()):
                    if is_qmake_intermediate(entry.name) and self._entry_status(entry) and entry.is_file():
                        entry.unlink()
            else:
                package = self._deployment_path(self._build_root, CMAKE_PACKAGE_DIR)
                package.mkdir()
                for entry in list(self._build_root.iterdir()):
                    if entry == package or is_qmake_intermediate(entry.name):
                        continue
                    self._entry_status(entry)
                    entry.rename(self._deployment_path(package, entry.name))
                build_dir = package
        self._stage = Stage.PUBLISHING
        self.progress_signal.emit(BuildPhase.PUBLISHING)
        # An install tree may contain bin/, lib/ and share/; publish the complete tree.
        if self.options.install:
            build_dir = self._build_root / CMAKE_PACKAGE_DIR
        if self._enhanced:
            write_report(build_dir, self._report_metadata(build_dir), diagnostics=self._diagnostics,
                         cancel_check=self._check_cancelled)
        published = self._publish(build_dir)
        if self._prepared_symbols is not None:
            self._publish_symbols(self._prepared_symbols)
        self.artifact_path = published
        if self._enhanced and self.options.output_format != "folder":
            artifact = create_artifact(published, format=self.options.output_format,
                name=self.options.package_name or exe_path.stem, version=self.options.package_version,
                cancel_check=self._check_cancelled, options=self.options, log=self.output_signal.emit)
            self.artifact_path = artifact
            self.output_signal.emit(tr("Package artifact: {path}").format(path=artifact) + "\n")
        self._finish(published)

    def _finish_inspection(self) -> None:
        self._need_clean = True
        self._finish()

    def _stage_qmake_package(self) -> None:
        package = self._deployment_path(self._build_root, CMAKE_PACKAGE_DIR)
        package.mkdir(exist_ok=True)
        staged = []
        if len({path.name.casefold() for path in self._executables}) != len(self._executables):
            raise ValueError("Selected executable filenames must be unique in a shared Windows deployment directory.")
        for binary in self._executables:
            if not binary.is_file():
                raise FileNotFoundError(f"Executable not found: {binary}")
            target = self._deployment_path(package, binary.name)
            self._copy_resource_file(binary, target)
            for library in binary.parent.glob("*.dll"):
                self._copy_resource_file(library, self._deployment_path(package, library.name))
            staged.append(target)
        for item in qmake.read_artifacts(self._build_root, Path(self.output_path), self.is_release, self.options):
            binary = self._build_root / item.artifact
            if item.kind == "library" and binary.is_file():
                relative = getattr(item, "deployment_relative", None)
                destination = self._deployment_path(package, relative.as_posix() if relative else binary.name)
                destination.parent.mkdir(parents=True, exist_ok=True)
                self._copy_resource_file(binary, destination)
                self._project_binaries.append(destination)
        self._executables = staged
        self._artifact = staged[0].relative_to(self._build_root)
        if self._publication_dir is None:
            self._publication_dir = Path(self.output_path) / ("release" if self.is_release else "debug")

    def _prepare_manual_dependencies(self, executable: Path) -> list[str]:
        binary_entries = [
            entry for entry in self.external_sources if entry.get("Type") in (QT_LIBRARY, QT_PLUGIN)
        ]
        manual_imports = {
            entry["Import"] for entry in self.external_sources if entry.get("Type") == QML_MODULE
        }
        if self._capabilities and (self._capabilities.major == 4 or self._capabilities.linkage == "static"):
            if self._capabilities.linkage != "static":
                self.copy_sources_to_output(binary_entries, str(executable.parent))
            return [str(executable)]
        if not (binary_entries or manual_imports):
            return [str(executable)]

        self._stage = Stage.QT_STAGING
        qt_bin = Path(self.qt_bin)
        major = qt_major_version(qt_bin)
        debug = qt_debug_runtime(qt_bin, self.is_release)
        core = qt_core_binary(qt_bin, debug)
        self.copy_sources_to_output(
            [entry for entry in binary_entries if Path(entry["Source"]) != core],
            str(executable.parent),
        )
        binaries = [str(executable), *(entry["Source"] for entry in binary_entries)]
        if manual_imports:
            for spec in manual_imports:
                if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?: \d+\.\d+)?", spec):
                    raise ValueError(f"Invalid Qt QML import: {spec}")
            directory = self._deployment_path(self._build_root, ".qt-selected-qml")
            directory.mkdir()
            self._manual_qml_file = directory / "imports.qml"
            self._manual_qml_file.write_text(
                "".join(f"import {spec}\n" for spec in sorted(manual_imports)) + "\nQtObject {}\n",
                encoding="utf-8",
            )
            self._qml_resource_sources.add(self._manual_qml_file)
            # Qt 5 decides whether to scan QML from the primary binary.
            binaries.insert(0, str(runtime_binary(qt_bin / f"Qt{major}Quick.dll", debug)))
        return ["--dir", str(executable.parent), *dict.fromkeys(binaries)]

    def _start_qml_check(self, build_dir: Path, *, source_only: bool = False) -> None:
        project_dir = Path(self.project_file).parent
        args = self._qml_check_sources(project_dir)
        if not source_only:
            kwargs = {"package_root": self._build_root / CMAKE_PACKAGE_DIR} if self.options.install else {}
            args.extend(("-importPath", *(str(path) for path in qml_runtime_dirs(build_dir, self._qml_runtime[0], **kwargs))))
        self._start_process(
            Stage.QML_SOURCE_CHECK if source_only else Stage.QML_CHECK,
            Path(self.qt_bin) / "qmlimportscanner.exe",
            args,
        )

    def _read_qml_resource_sources(self, project_dir: Path) -> set[Path]:
        return qml.read_resource_sources(project_dir, self._resource_collections, self._check_cancelled)

    def _qml_sources(self, project_dir: Path) -> list[Path]:
        if self._qml_source_list is None:
            self._qml_source_list = ([] if self.options.mode == "deploy" else qml.list_sources(
                project_dir, Path(self.output_path), self._qml_resource_sources, self._check_cancelled
            ))
            if self.options.qml_source:
                extra = Path(self.options.qml_source).resolve(strict=True)
                if not extra.is_dir():
                    raise ValueError(f"QML source folder not found: {extra}")
                self._qml_source_list = list(dict.fromkeys((*self._qml_source_list, *qml.list_sources(
                    extra, Path(self.output_path), (), self._check_cancelled))))
        return self._qml_source_list

    def _copy_qml_sources(self, project_dir: Path) -> Path | None:
        return qml.copy_sources(
            self._qml_sources(project_dir), self._build_root, self._manual_qml_file, self._check_cancelled
        )

    def _qml_check_sources(self, project_dir: Path) -> list[str]:
        return qml.scan_arguments(self._qml_sources(project_dir), self._build_root)

    def _qml_import_dirs(self, project_dir: Path) -> list[str]:
        return qml.import_directories(project_dir, self._qml_import_paths, self._environment)

    def _finish(
        self, build_dir: Path | None = None, *, error: str | None = None, cleanup: bool = True
    ) -> None:
        if self._stage is None:
            return
        for stderr, redactor in self._output_lines.items():
            self._emit_process_output(redactor.feed("", final=True), stderr)
        error = getattr(self, "_timeout_error", None) or error
        self._timeout_error = None
        self._activity_timer.stop()
        if error and self._enhanced and self.options.keep_failed:
            cleanup = False
        if error and self._enhanced and self._build_root is not None and self._build_root.is_dir():
            try:
                diagnostics_dir = self._build_root / ".qt-diagnostics"
                diagnostics_dir.mkdir(exist_ok=True)
                write_report(diagnostics_dir, {**self._report_metadata(), "error": error},
                             diagnostics=self._diagnostics, status="failed")
            except (OSError, ValueError) as exc:
                self.output_signal.emit(tr("[Warning] Could not write failure report: {error}").format(error=exc) + "\n")
            if not cleanup:
                error += "\n" + tr("Build files retained at {path}.").format(path=self._build_root)
        try:
            if (
                cleanup
                and self._build_root is not None
                and self._build_root.exists()
                and (error or self._need_clean)
            ):
                self.clean_build_files()
        except (OSError, ValueError) as exc:
            cleanup_error = tr("Could not clean temporary build files: {error}").format(error=exc)
            logger.warning(cleanup_error)
            if error:
                error = f"{error}\n{cleanup_error}"
            else:
                self.output_signal.emit(tr("[Warning] {message}").format(message=cleanup_error) + "\n")
        finally:
            if self.task_log is not None:
                if error:
                    self.task_log.write(sanitize_text(error) + "\n")
                self.task_log.close()
            self._build_root = None
            self._qml_resource_sources.clear()
            self._qml_source_list = None
            self._manual_qml_file = None
            self._qml_runtime = None
            self._qml_plugins.clear()
            self._qml_scan_output.clear()
            self._qml_scan_diagnostics.clear()
            self._optional_qml_imports.clear()
            self._msvc_env_output.clear()
            self._msvc_vcvars = None
            self._cmake_targets = []
            self._stage = None
            if self._shutting_down:
                self.thread().quit()

        if error:
            logger.error(error)
            self.error_signal.emit(error)
            return
        if build_dir is None and self.options.list_targets:
            self.inspection_finished_signal.emit()
            return
        logger.info(f"Build successful to directory: {build_dir}")
        self.finished_signal.emit(build_dir)

    def _publish(self, build_dir: Path) -> Path:
        root = Path(self.output_path)
        target = self._deployment_path(root, self._publication_dir.relative_to(root).as_posix())
        target.parent.mkdir(parents=True, exist_ok=True)
        for number in count(1):
            name = target.name if number == 1 else f"{target.name}-{number}"
            candidate = self._deployment_path(root, (target.parent / name).relative_to(root).as_posix())
            # Sync clients can keep new package files busy briefly after deployment.
            for delay in (0.05, 0.15, 0.3, 0.7, 0.9, None):
                self._check_cancelled()
                if self._entry_status(candidate) is not None:
                    break
                try:
                    return build_dir.rename(candidate)
                except FileExistsError:
                    # A concurrent build can claim the name after the check above.
                    break
                except OSError as exc:
                    if delay is None or getattr(exc, "winerror", None) not in (
                        winerror.ERROR_ACCESS_DENIED,
                        winerror.ERROR_SHARING_VIOLATION,
                        winerror.ERROR_LOCK_VIOLATION,
                    ):
                        raise
                    self._cancel_event.wait(delay)

    _entry_status = staticmethod(entry_status)

    _deployment_path = staticmethod(deployment_path)

    def _check_cancelled(self) -> None:
        if self._cancel_event.is_set():
            raise BuildCancelled(BUILD_STOPPED_MESSAGE)
        now = time.monotonic()
        if self._stage != self._deadline_stage:
            self._deadline_stage, self._deadline_since = self._stage, now
        if ((self.options.total_timeout and now - self._build_started >= self.options.total_timeout)
            or (self.options.stage_timeout and now - self._deadline_since >= self.options.stage_timeout)):
            raise TimeoutError(tr("The build exceeded its configured time limit."))

    @pyqtSlot(str)
    def _record_output(self, text: str) -> None:
        if self.task_log is not None:
            self.task_log.write(text)
            if self.task_log.failed and not self._task_log_warned:
                self._task_log_warned = True
                self.output_signal.emit(tr("The full task log could not be saved; available output is kept on screen.") + "\n")

    def _publish_symbols(self, source: Path) -> None:
        from deployment.artifacts import _output
        from deployment.signing import write_checksum
        if source.parent.resolve() == Path(self.output_path).resolve():
            write_checksum(source, self._check_cancelled)
            self.output_signal.emit(tr("Debug symbols: {path}").format(path=source) + "\n")
            return
        target, stream = _output(Path(self.output_path), source.stem, source.suffix)
        try:
            with stream, source.open("rb") as origin:
                while block := origin.read(1024 * 1024):
                    self._check_cancelled()
                    stream.write(block)
            write_checksum(target, self._check_cancelled)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        self.output_signal.emit(tr("Debug symbols: {path}").format(path=target) + "\n")

    def _copy_resource_file(self, source, destination) -> None:
        self._check_cancelled()
        source, destination = Path(source), Path(destination)
        self._entry_status(source)
        if self._entry_status(destination) is not None:
            if destination.is_file() and filecmp.cmp(source, destination, shallow=False):
                self._sources.setdefault(destination, source)
                return
            raise FileExistsError(f"Resource destination already exists: {destination}")

        with source.open("rb") as input_file:
            output_file = destination.open("xb")
            try:
                with output_file:
                    while block := input_file.read(shutil.COPY_BUFSIZE):
                        self._check_cancelled()
                        output_file.write(block)
                shutil.copystat(source, destination)
                self._sources[destination] = source
            except (OSError, BuildCancelled):
                destination.unlink(missing_ok=True)
                raise

    def _copy_resource_directory(self, source: Path, destination: Path) -> None:
        def check_children(directory, names):
            self._check_cancelled()
            source_dir = Path(directory)
            target_dir = destination / source_dir.relative_to(source)
            self._entry_status(target_dir)
            for name in names:
                self._entry_status(source_dir / name)
                self._deployment_path(target_dir, name)
            return []

        shutil.copytree(
            source,
            destination,
            dirs_exist_ok=True,
            ignore=check_children,
            copy_function=self._copy_resource_file,
        )

    _resource_source = staticmethod(resource_source)

    def copy_sources_to_output(self, external_source, output_dir: str) -> None:
        """
        Copy source files and folders to the output directory based on the external source.
        """
        package_dir = Path(output_dir)

        for entry in external_source:
            self._check_cancelled()
            src = entry.get("Source")
            dest_rel = entry.get("Destination")
            logger.info(f"Try to copy {src} to {dest_rel}")

            try:
                source = self._resource_source(entry)
                dest = self._deployment_path(package_dir, dest_rel)
                if source.is_dir() and (
                    source.is_relative_to(package_dir) or package_dir.is_relative_to(source)
                ):
                    raise ValueError(f"Resource source overlaps the package: {source}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                if source.is_dir():
                    self._copy_resource_directory(source, dest)
                else:
                    self._copy_resource_file(source, dest)
                logger.info(f"Copied {src} -> {dest}")
                self.output_signal.emit(tr("Copied {source} -> {destination}").format(source=src, destination=dest))

            except (OSError, ValueError) as e:
                raise OSError(f"Failed to copy {src} to {dest_rel}: {e}") from e

        logger.info("All external sources copied successfully.")

    def clean_build_files(self, subdirectory: str | None = None) -> None:
        """Remove only the temporary compiler output for this build."""
        directory = self._deployment_path(Path(self.output_path), self._build_root.name)
        if directory != self._build_root:
            raise ValueError(f"Unexpected intermediate directory: {directory}")
        if subdirectory is not None:
            directory = self._deployment_path(directory, subdirectory)
        if directory.exists():
            shutil.rmtree(directory, onerror=self._remove_readonly)
        logger.info(f"Cleaned temporary build directory: {directory}")
        self.output_signal.emit(tr("Cleaned temporary build files.") + "\n")

    _remove_readonly = staticmethod(remove_readonly)

    @pyqtSlot()
    def stop_process(self) -> bool:
        """Request cancellation and let the process runner confirm exit."""
        if self._stage is None:
            return False
        self._cancel_event.set()
        if self.process.running:
            self.process.terminate()
        else:
            self._finish(error=BUILD_STOPPED_MESSAGE)
        return True

    @pyqtSlot()
    def shutdown(self) -> None:
        self._shutting_down = True
        if self._stage is None:
            self.thread().quit()
        else:
            self.stop_process()
