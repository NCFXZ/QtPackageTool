# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless commands and reproducible, sequential build matrices."""

import argparse
import itertools
import json
import os
import signal
import sys
import tempfile
import time
from pathlib import Path
from threading import Event
from dataclasses import replace

from build.options import BACKENDS, CONFIGURATIONS, BuildOptions
from toolchains.capabilities import inspect_kit, probe_kit, compatibility_status, deep_probe_kit


COMMANDS = ("kits", "inspect-kit", "preflight", "build", "deploy", "targets", "batch", "artifact", "profiles")


def _write_batch_report(path: Path, value: dict, *, reserve=False) -> None:
    """Reserve a new result before work, then atomically checkpoint owned output."""
    from deployment.reports import redact_metadata
    value = redact_metadata(value)
    if reserve:
        with path.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".qt-batch-", suffix=".json", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _run_batch(args, cancel: Event) -> dict:
    from deployment.reports import redact_metadata
    jobs = expand_batch(_json_file(args.file), args.file.resolve().parent)
    results = []
    value = {"ok": False, "status": "running", "results": results}
    if args.report:
        _write_batch_report(args.report, value, reserve=True)
    for index, job in enumerate(jobs, 1):
        if cancel.is_set():
            break
        print(f"[{index}/{len(jobs)}] {job['project']} / {job['options']['configuration']}", file=sys.stderr)
        try:
            item = run_job(job, cancel_event=cancel, log=lambda text: print(text, file=sys.stderr))
        except (OSError, ValueError, RuntimeError) as exc:
            item = {"ok": False, "error": str(exc)}
        results.append({"index": index, "job": job, **item})
        if args.report:
            try:
                _write_batch_report(args.report, value)
            except (OSError, ValueError) as exc:
                # Keep completed jobs in stdout even if the disk fills mid-run.
                value["report_error"] = str(exc)
                break
        if args.fail_fast and not item["ok"]:
            break
    value.update(ok=len(results) == len(jobs) and all(item["ok"] for item in results)
                 and not value.get("report_error") and not cancel.is_set(),
                 status="cancelled" if cancel.is_set() else "complete")
    if args.report and not value.get("report_error"):
        try:
            _write_batch_report(args.report, value)
        except (OSError, ValueError) as exc:
            value.update(ok=False, report_error=str(exc))
    return redact_metadata(value)


def _json_file(path: Path):
    if path.stat().st_size > 1024 * 1024:
        raise ValueError("The job file exceeds 1 MiB.")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except RecursionError as exc:
        raise ValueError("The job file is nested too deeply.") from exc


def _qt_bin(value: str) -> Path:
    path = Path(value).expanduser().resolve()
    return path / "bin" if path.name.casefold() != "bin" and (path / "bin").is_dir() else path


def expand_batch(document: dict, base: Path) -> list[dict]:
    """Expand explicit jobs and an optional Qt/configuration/backend matrix."""
    if not isinstance(document, dict) or not isinstance(document.get("jobs"), list):
        raise ValueError("Batch JSON must contain a jobs array.")
    defaults = document.get("defaults", {})
    if not isinstance(defaults, dict):
        raise ValueError("Batch defaults must be an object.")
    if set(document) - {"jobs", "defaults"}:
        raise ValueError("Batch fields are jobs and defaults.")
    result = []
    for entry in document["jobs"]:
        if not isinstance(entry, dict):
            raise ValueError("Each batch job must be an object.")
        job = {**defaults, **entry}
        if set(job) - {"project", "qt", "output", "compiler", "options", "matrix", "jobs", "keep_build", "external"}:
            raise ValueError("The batch job contains unknown fields.")
        if not isinstance(defaults.get("options", {}), dict) or not isinstance(entry.get("options", {}), dict):
            raise ValueError("Batch options must be an object.")
        options = {**defaults.get("options", {}), **entry.get("options", {})}
        matrix = job.pop("matrix", {})
        if not isinstance(matrix, dict) or set(matrix) - {"qt", "configuration", "backend"}:
            raise ValueError("Matrix fields are qt, configuration and backend.")
        dimensions = [matrix.get("qt", [job.get("qt")]),
                      matrix.get("configuration", [options.get("configuration", "Release")]),
                      matrix.get("backend", [options.get("backend", "windows")])]
        if any(not isinstance(values, list) or not values for values in dimensions):
            raise ValueError("Matrix dimensions must be non-empty arrays.")
        for qt, configuration, backend in itertools.product(*dimensions):
            expanded = {**job, "qt": qt, "options": {**options, "configuration": configuration, "backend": backend}}
            for key in ("project", "qt", "output", "compiler"):
                if key in expanded and expanded[key] is not None:
                    if not isinstance(expanded[key], str) or not expanded[key]:
                        raise ValueError(f"Batch {key} must be a non-empty path string.")
                    path = Path(expanded[key]).expanduser()
                    expanded[key] = str(path if path.is_absolute() else (base / path).resolve())
            for key in ("project", "qt", "output"):
                if not expanded.get(key):
                    raise ValueError(f"Every batch job requires {key}.")
            external = expanded.get("external", [])
            if not isinstance(external, list):
                raise ValueError("Batch external resources must be an array.")
            entries = []
            for resource in external:
                if (not isinstance(resource, dict) or not isinstance(resource.get("Source"), str)
                    or not resource["Source"] or not isinstance(resource.get("Destination"), str)):
                    raise ValueError("Each external resource requires Source and Destination strings.")
                source = Path(resource["Source"])
                entries.append({**resource, "Source": str(source if source.is_absolute() else (base / source).resolve())})
            expanded["external"] = entries
            for key in ("toolchain_file", "qml_source", "smoke_working_directory", "installer_icon", "license_file", "runtime_redist", "sign_tool", "sign_certificate"):
                value = expanded["options"].get(key)
                if value is not None and not isinstance(value, str):
                    raise ValueError(f"{key} must be a path string.")
                if value and not Path(value).is_absolute():
                    expanded["options"][key] = str((base / value).resolve())
            paths = expanded["options"].get("dependency_paths", [])
            if not isinstance(paths, (list, tuple)) or not all(isinstance(path, str) and path for path in paths):
                raise ValueError("dependency_paths must contain path strings.")
            expanded["options"]["dependency_paths"] = [str(Path(path) if Path(path).is_absolute() else (base / path).resolve()) for path in paths]
            BuildOptions.from_dict(expanded["options"])
            result.append(expanded)
            if len(result) > 256:
                raise ValueError("A batch is limited to 256 jobs.")
    if not result:
        raise ValueError("The batch contains no jobs.")
    return result


def _compiler(qt_bin: Path, requested: str | None = None):
    from toolchains.discovery import discover_toolchains, matching_compiler, qt_toolchain
    kit = qt_toolchain(qt_bin)
    _, compilers = discover_toolchains(str(qt_bin.parent))
    if requested:
        _, explicit = discover_toolchains(requested)
        selected = Path(requested).resolve()
        if selected.is_file():
            compilers = [item for item in (*explicit, *compilers)
                         if item.executable and Path(item.executable).resolve() == selected]
        else:
            compilers = [item for item in (*explicit, *compilers)
                         if item.directory.resolve().is_relative_to(selected)
                         or selected.is_relative_to(item.directory.resolve())]
    compiler = matching_compiler(kit, compilers)
    if compiler is None:
        raise ValueError("No compatible compiler found. Pass --compiler with its installation folder.")
    return compiler


def run_job(job: dict, *, cancel_event: Event | None = None, log=print) -> dict:
    started = time.monotonic()
    options = BuildOptions.from_dict(job.get("options"))
    if any("[redacted]" in argument for values in (options.cmake_arguments, options.qmake_arguments, options.smoke_arguments) for argument in values):
        raise ValueError("Replace redacted secret placeholders before running this job.")
    if options.list_targets and options.output_format != "folder":
        options = replace(options, output_format="folder")
    jobs = job.get("jobs", os.cpu_count() or 8)
    if isinstance(jobs, bool) or not isinstance(jobs, int) or not 1 <= jobs <= 1024:
        raise ValueError("Parallel jobs must be an integer between 1 and 1024.")
    project, qt, output = Path(job["project"]).resolve(), _qt_bin(job["qt"]), Path(job["output"]).resolve()
    cancel = cancel_event or Event()
    def check_cancelled():
        if cancel.is_set():
            raise InterruptedError("Build cancelled.")
    if options.backend != "windows":
        from build.platforms import run_platform_job
        from app.task_logs import TaskLog
        from deployment.reports import sanitize_text
        task_log = TaskLog()
        def task_output(text):
            text = sanitize_text(text)
            task_log.write(text if text.endswith("\n") else text + "\n")
            log(text)
        try:
            path = run_platform_job(project, qt, output, options=options,
                                    jobs=jobs, cancel_check=check_cancelled, log=task_output)
        except (OSError, ValueError, RuntimeError) as exc:
            task_output(str(exc))
            return {"ok": False, "error": sanitize_text(str(exc)), "task_log": str(task_log.path) if task_log.path else None}
        finally:
            task_log.close()
        result = {"ok": True, "path": str(path), "seconds": round(time.monotonic() - started, 2),
                  "task_log": str(task_log.path) if task_log.path else None}
        if options.list_targets:
            result.update(status="configured", targets=_json_file(path / "available-targets.json"))
        return result
    if os.name != "nt":
        raise ValueError("The Windows backend requires a Windows host.")
    from PyQt6.QtCore import QCoreApplication, QEventLoop, QTimer
    from build.compiler import QtCompiler
    app = QCoreApplication.instance() or QCoreApplication(["QtPackageTool CLI"])
    loop = QEventLoop()
    builder = QtCompiler()
    result = {}
    def finish(path):
        result.update(ok=True, path=str(path), artifact=str(builder.artifact_path or path))
        loop.quit()
    def fail(error):
        result.update(ok=False, error=error)
        loop.quit()
    builder.output_signal.connect(lambda text: log(text.rstrip()))
    builder.finished_signal.connect(finish)
    builder.error_signal.connect(fail)
    builder.targets_signal.connect(lambda targets: result.update(targets=targets))
    builder.inspection_finished_signal.connect(lambda: (result.update(ok=True), loop.quit()))
    compiler = None if options.mode == "deploy" else _compiler(qt, job.get("compiler"))
    poll = QTimer()
    poll.setInterval(100)
    def stop():
        if cancel.is_set():
            builder.stop_process()
    poll.timeout.connect(stop)
    poll.start()
    builder.compile_qt_project(str(project), str(qt), compiler, str(output), job.get("external", []),
        options.build_type() != "Debug", not job.get("keep_build", False), jobs,
        options, cancel_event=cancel)
    if builder._stage is not None:
        loop.exec()
    poll.stop()
    # Keep the application alive until the builder and its timers are released.
    builder.deleteLater()
    app.processEvents()
    result["seconds"] = round(time.monotonic() - started, 2)
    result["task_log"] = str(builder.task_log.path) if getattr(builder, "task_log", None) and builder.task_log.path else None
    return result


def _add_project_arguments(parser):
    parser.add_argument("project")
    parser.add_argument("--qt", required=True, help="Qt installation or bin folder")
    parser.add_argument("--output", required=True)
    parser.add_argument("--compiler")
    parser.add_argument("--config", choices=CONFIGURATIONS, default="Release")
    parser.add_argument("--backend", choices=BACKENDS, default="windows")
    parser.add_argument("--target", action="append", default=[])
    parser.add_argument("--preset", default="")
    parser.add_argument("--cmake-arg", action="append", default=[])
    parser.add_argument("--qmake-arg", action="append", default=[])
    parser.add_argument("--toolchain", default="")
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--dependency-path", action="append", default=[])
    parser.add_argument("--qml-source", default="")
    parser.add_argument("--smoke-test", action="store_true")
    parser.add_argument("--smoke-arg", action="append", default=[])
    parser.add_argument("--smoke-timeout", type=float, default=10)
    parser.add_argument("--smoke-working-directory", default="")
    parser.add_argument("--format", choices=("folder", "zip", "inno"), default="folder")
    parser.add_argument("--name", default="")
    parser.add_argument("--package-version", default="1.0.0")
    parser.add_argument("--discard-failed", action="store_true")
    parser.add_argument("--keep-build", action="store_true")
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 8)
    parser.add_argument("--resource", action="append", default=[], help="External resource as a JSON object")
    _add_distribution_arguments(parser)


def _add_distribution_arguments(parser):
    for field, default in (("stage-timeout", 0), ("total-timeout", 0), ("installer-timeout", 900), ("idle-warning-seconds", 120)):
        parser.add_argument("--" + field, type=float, default=default)
    for flag in ("no-translations", "no-opengl-sw", "no-system-d3d-compiler", "archive-symbols", "desktop-shortcut"):
        parser.add_argument("--" + flag, action="store_true")
    for flag in ("translation-language", "exclude", "installer-language"):
        parser.add_argument("--" + flag, action="append", default=[])
    for flag in ("installer-app-id", "publisher", "installer-icon", "license-file", "runtime-redist", "sign-tool",
                 "sign-certificate", "sign-thumbprint", "sign-timestamp"):
        parser.add_argument("--" + flag, default="")
    parser.add_argument("--runtime-policy", choices=("external", "redist", "app-local"), default="external")


def _distribution_options(args):
    names = ("stage_timeout", "total_timeout", "installer_timeout", "idle_warning_seconds", "no_translations", "no_opengl_sw",
             "no_system_d3d_compiler", "archive_symbols", "desktop_shortcut", "installer_app_id", "publisher", "installer_icon",
             "license_file", "runtime_policy", "runtime_redist", "sign_tool", "sign_certificate", "sign_thumbprint", "sign_timestamp")
    return {**{name: getattr(args, name) for name in names}, "translation_languages": tuple(args.translation_language),
            "exclude_patterns": tuple(args.exclude), "installer_languages": tuple(args.installer_language or ("english",))}


def _resources(values):
    result = []
    for value in values:
        if len(value) > 65536:
            raise ValueError("An external resource argument exceeds 64 KiB.")
        try:
            item = json.loads(value)
        except RecursionError as exc:
            raise ValueError("An external resource argument is nested too deeply.") from exc
        if not isinstance(item, dict) or not all(isinstance(item.get(key), str) and item[key] for key in ("Source", "Destination")):
            raise ValueError("External resources require Source and Destination strings.")
        result.append(item)
    return result


def main(argv=None) -> int:
    from app.runtime_gate import application_guard
    try:
        with application_guard() as allowed:
            if not allowed:
                print(json.dumps({"ok": False, "error": "An application update is in progress. Try again after it finishes."}), file=sys.stderr)
                return 1
            return _main(argv)
    except RuntimeError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1


def _main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="QtPackageTool", description="Build, deploy and inspect Qt projects")
    commands = parser.add_subparsers(dest="command", required=True)
    kits = commands.add_parser("kits")
    kits.add_argument("--root")
    inspect = commands.add_parser("inspect-kit")
    inspect.add_argument("--qt", required=True)
    checks = inspect.add_mutually_exclusive_group()
    checks.add_argument("--probe", action="store_true")
    checks.add_argument("--deep-probe", choices=("Core", "Widgets", "Quick"), action="append", default=[])
    inspect.add_argument("--compiler")
    inspect.add_argument("--timeout", type=float, default=120)
    inspect.add_argument("--evidence", type=Path)
    for command in ("preflight", "build", "deploy", "targets"):
        _add_project_arguments(commands.add_parser(command))
    batch = commands.add_parser("batch")
    batch.add_argument("file", type=Path)
    batch.add_argument("--fail-fast", action="store_true")
    batch.add_argument("--report", type=Path)
    artifact = commands.add_parser("artifact")
    artifact.add_argument("folder", type=Path)
    artifact.add_argument("--format", choices=("zip", "inno"), required=True)
    artifact.add_argument("--name", default="")
    artifact.add_argument("--package-version", default="1.0.0")
    artifact.add_argument("--sign-target", action="append", default=[], help="Relative path to an owned project EXE/DLL")
    _add_distribution_arguments(artifact)
    profiles = commands.add_parser("profiles")
    profiles.add_argument("action", choices=("list", "show", "import", "export", "delete", "command", "batch"))
    profiles.add_argument("name", nargs="?")
    profiles.add_argument("--file", type=Path)
    profiles.add_argument("--store", type=Path)
    args = parser.parse_args(argv)
    cancel = Event()
    previous = signal.signal(signal.SIGINT, lambda *_: cancel.set())
    try:
        if args.command == "profiles":
            from app.profiles import ProfileStore, load_profile, export_session, export_batch, cli_command
            store = ProfileStore(args.store)
            if args.action == "list":
                value = {"profiles": store.names()}
            elif args.action == "import":
                if not args.file:
                    raise ValueError("Profile import requires --file.")
                imported_name, session = load_profile(args.file)
                name = args.name or imported_name
                if name in store.names():
                    raise ValueError("A profile with that name already exists.")
                store.save(name, session)
                value = {"profile": name}
            elif not args.name:
                raise ValueError("This profile action requires a name.")
            elif args.action == "delete":
                store.delete(args.name)
                value = {"deleted": args.name}
            else:
                session = store.get(args.name)
                if args.action in ("export", "batch"):
                    if not args.file:
                        raise ValueError("Profile export requires --file.")
                    if args.action == "export":
                        export_session(session, args.file, name=args.name)
                    else:
                        export_batch(session, args.file)
                    value = {"path": str(args.file)}
                elif args.action == "command":
                    value = {"command": cli_command(session)}
                else:
                    from deployment.reports import redact_metadata
                    value = {"profile": args.name, "session": redact_metadata(session)}
        elif args.command == "inspect-kit":
            qt = _qt_bin(args.qt)
            compiler = _compiler(qt, args.compiler) if args.compiler or args.deep_probe else None
            if args.deep_probe:
                def check_cancelled():
                    if cancel.is_set():
                        raise InterruptedError("The compile/start check was cancelled.")
                value = deep_probe_kit(qt, compiler, modules=tuple(args.deep_probe), timeout=args.timeout, cancel_check=check_cancelled,
                                       output_callback=lambda text, stderr: print(text.rstrip(), file=sys.stderr))
                value["compatibility"] = compatibility_status(qt, compiler, value)
            elif args.evidence:
                value = compatibility_status(qt, compiler, _json_file(args.evidence))
            else:
                value = probe_kit(qt) if args.probe else inspect_kit(qt).to_dict()
        elif args.command == "kits":
            if os.name != "nt":
                raise ValueError("Automatic kit/compiler discovery is available on Windows. Use inspect-kit --qt PATH on this host.")
            from toolchains.discovery import discover_toolchains, toolchains_to_data
            value = toolchains_to_data(*discover_toolchains(args.root))
        elif args.command == "artifact":
            from deployment.artifacts import artifact_from_folder
            def check_cancelled():
                if cancel.is_set():
                    raise InterruptedError("Packaging cancelled.")
            options = BuildOptions(output_format=args.format, package_name=args.name, package_version=args.package_version,
                                   **_distribution_options(args))
            value = artifact_from_folder(args.folder, options=options, project_files=args.sign_target, cancel_check=check_cancelled,
                                         log=lambda text: print(text.rstrip(), file=sys.stderr))
        elif args.command == "batch":
            value = _run_batch(args, cancel)
        else:
            options = BuildOptions(mode="deploy" if args.command == "deploy" else "build",
                configuration=args.config, backend=args.backend, targets=tuple(args.target), preset=args.preset,
                cmake_arguments=tuple(args.cmake_arg), qmake_arguments=tuple(args.qmake_arg), toolchain_file=args.toolchain,
                install=args.install, list_targets=args.command == "targets", dependency_paths=tuple(args.dependency_path),
                qml_source=args.qml_source, smoke_test=args.smoke_test, smoke_arguments=tuple(args.smoke_arg),
                smoke_timeout=args.smoke_timeout, smoke_working_directory=args.smoke_working_directory,
                output_format=args.format, package_name=args.name, package_version=args.package_version,
                keep_failed=not args.discard_failed, **_distribution_options(args))
            if args.command == "preflight":
                if args.backend == "windows":
                    if os.name != "nt":
                        raise ValueError("The Windows preflight requires a Windows host. Select the matching --backend.")
                    from build.preflight import preflight
                    qt = _qt_bin(args.qt)
                    compiler = None
                    if Path(args.project).suffix.casefold() != ".exe":
                        try:
                            compiler = _compiler(qt, args.compiler)
                        except ValueError:
                            pass
                    value = preflight(Path(args.project), qt, compiler, Path(args.output), options=options,
                                      external_sources=_resources(args.resource)).to_dict()
                else:
                    from build.platforms import inspect_platform_environment
                    value = inspect_platform_environment(Path(args.project), _qt_bin(args.qt), options)
                    value["environment"] = {key: item for key, item in value["environment"].items()
                                            if key.upper() in ("PATH", "ANDROID_SDK_ROOT", "ANDROID_NDK_ROOT", "JAVA_HOME", "EMSDK", "EMSCRIPTEN", "EM_CONFIG")}
            else:
                value = run_job({"project": args.project, "qt": args.qt, "output": args.output,
                    "compiler": args.compiler, "options": options.to_dict(), "jobs": args.jobs, "keep_build": args.keep_build,
                    "external": _resources(args.resource)},
                    cancel_event=cancel, log=lambda text: print(text, file=sys.stderr))
        print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
        return 130 if cancel.is_set() else (0 if value.get("ok", True) else 1)
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 130 if cancel.is_set() else 1
    finally:
        signal.signal(signal.SIGINT, previous)
