# SPDX-License-Identifier: GPL-3.0-or-later

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from build import cmake, platforms
from build.options import BuildOptions
from toolchains.models import Toolchain
from toolchains import discovery
from build.preflight import PreflightIssue, PreflightReport, display_issue, windows_path_warnings
from toolchains.capabilities import KitCapabilities, deep_probe_kit, compatibility_status, dependency_suggestions


def write(path, contents=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    return path


class ToolchainRobustnessTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def arguments(self, extra):
        return cmake.configure_arguments(self.root / "CMakeLists.txt", self.root / "build", self.root / "Qt/bin",
                                         Toolchain(self.root / "compiler/bin", "x86_64"), True,
                                         self.root / "ninja.exe", BuildOptions(cmake_arguments=extra))

    def test_explicit_generators_do_not_inherit_ninja(self):
        for generator in ("MinGW Makefiles", "NMake Makefiles", "Visual Studio 17 2022"):
            with self.subTest(generator=generator):
                args = self.arguments(("-G", generator))
                self.assertFalse(any("CMAKE_MAKE_PROGRAM=" in item and "ninja.exe" in item for item in args))
                if generator.startswith("Visual Studio"):
                    self.assertFalse(any("CMAKE_CXX_COMPILER=" in item for item in args))
        args = self.arguments(("-GNinja", "-DCMAKE_MAKE_PROGRAM=C:/user/ninja.exe"))
        self.assertEqual([item for item in args if "CMAKE_MAKE_PROGRAM=" in item], ["-DCMAKE_MAKE_PROGRAM=C:/user/ninja.exe"])

    def test_presets_allow_bom_cycles_and_skip_hidden_names(self):
        write(self.root / "CMakePresets.json", '\ufeff' + json.dumps({"include": ["extra.json"], "configurePresets": [{"name": "root"}]}))
        write(self.root / "extra.json", json.dumps({"include": ["CMakePresets.json"], "configurePresets": [{"name": "hidden", "hidden": True}, {"name": "extra"}]}))
        self.assertEqual(cmake.configure_presets(self.root), ["extra", "root"])

    def test_presets_reject_deep_or_oversized_json_without_crashing(self):
        path = write(self.root / "CMakePresets.json", '[' * 2000 + '0' + ']' * 2000)
        self.assertEqual(cmake.configure_presets(self.root), [])
        write(path, ' ' * (cmake.MAX_PRESET_BYTES + 1))
        self.assertEqual(cmake.configure_presets(self.root), [])

    def test_presets_limit_include_fanout(self):
        write(self.root / "CMakePresets.json", json.dumps({"include": [f"{index}.json" for index in range(10)]}))
        for index in range(10):
            write(self.root / f"{index}.json", json.dumps({"configurePresets": [{"name": str(index)}]}))
        with patch.object(cmake, "MAX_PRESET_FILES", 3):
            self.assertEqual(cmake.configure_presets(self.root), ["0", "1"])

    def test_legacy_shallow_visual_studio_directory_does_not_assume_modern_depth(self):
        compiler = Toolchain(Path("C:/VS2015/VC"), "x86", kind="msvc", msvc="19.0")
        with patch.object(Path, "is_file", return_value=False), patch.object(discovery, "_legacy_msvc_toolchains", return_value=[compiler]):
            self.assertEqual(discovery.msvc_toolchains([(Path("C:/VS2015"), "VS2015")]), [compiler])

    def test_discovery_honors_cancellation_and_timeout(self):
        def stop():
            raise InterruptedError("cancelled")
        with self.assertRaises(InterruptedError):
            discovery.discover_toolchains(cancel_check=stop)
        with patch.object(discovery.time, "monotonic", side_effect=[0, 100]), self.assertRaises(TimeoutError):
            discovery.discover_toolchains(timeout=1)

    def test_msys2_runtime_flavors_require_known_matching_abi(self):
        gcc = write(self.root / "msys64/ucrt64/bin/g++.exe")
        write(gcc.parent / "mingw32-make.exe")
        write(self.root / "msys64/ucrt64/lib/gcc/x86_64-w64-mingw32/13.2.0/version")
        compiler = discovery.mingw_toolchain(gcc.parent)
        self.assertEqual((compiler.arch, compiler.gcc, compiler.flavor), ("x86_64", "13.2", "gcc-ucrt"))
        self.assertFalse(Toolchain(self.root / "Qt/bin", "x86_64", "13.2").matches(compiler))
        self.assertFalse(Toolchain(self.root / "Qt/bin", "x86_64", "13.2", flavor="gcc-msvcrt").matches(compiler))
        self.assertTrue(Toolchain(self.root / "Qt/bin", "x86_64", "13.2", flavor="gcc-ucrt").matches(compiler))
        self.assertIn((self.root / "msys64", gcc.parent), list(discovery._mingw_bins([self.root / "msys64"])))

    def test_preflight_translates_templates_without_changing_paths(self):
        issue = PreflightIssue("error", "test", "Missing tool: qmake.exe", "C:/项目/a.pro", "Missing tool: {tool}", {"tool": "qmake.exe"})
        translate = lambda value: {"Missing tool: {tool}": "缺少工具：{tool}", "Preflight needs attention.": "检查未通过", "ERROR": "错误"}.get(value, value)
        report = PreflightReport(KitCapabilities(), [issue])
        self.assertEqual(display_issue(report.to_dict()["issues"][0], translate), "缺少工具：qmake.exe")
        self.assertIn("[错误] 缺少工具：qmake.exe (C:/项目/a.pro)", report.format_text(translate))
        self.assertEqual(display_issue(issue, lambda value: "{bad}"), issue.message)

    def test_windows_path_risks_are_advisory_and_encoding_specific(self):
        issues = windows_path_warnings(["C:/项目/a.pro", "C:/" + "long/" * 50], encoding="cp1252", long_paths=False)
        self.assertEqual({item["code"] for item in issues}, {"paths.codepage", "paths.windows_long"})
        self.assertEqual(windows_path_warnings(["C:/项目/a.pro"], encoding="utf-8", long_paths=True), [])

    def test_linux_dependency_validation_uses_c_locale_and_resolved_paths(self):
        clean = platforms._linux_dependency_environment({"LANG": "de_DE.UTF-8", "QT_PLUGIN_PATH": "developer", "LD_LIBRARY_PATH": "developer"})
        self.assertEqual((clean["LC_ALL"], clean["LANGUAGE"]), ("C", "C"))
        self.assertNotIn("LD_LIBRARY_PATH", clean)
        package = self.root / "package"
        (package / "bin").mkdir(parents=True)
        inside = write(package / "lib/Qt6Core.so")
        outside = write(self.root / "external/Qt6Core.so")
        inside_path = package / "bin/../lib/Qt6Core.so"
        outside_path = package / "bin/../../external/Qt6Core.so"
        self.assertFalse(platforms._linux_qt_outside(package, f"libQt6Core.so => {inside_path} (0xabcd)"))
        self.assertTrue(platforms._linux_qt_outside(package, f"libQt6Core.so => {outside_path} (0xabcd)"))

    def probe_kit(self, qmake=True):
        qt_bin = self.root / "Qt/6.5.3/mingw_64/bin"
        write(qt_bin.parent / "mkspecs/qconfig.pri", "QT_VERSION = 6.5.3\nQT_ARCH = x86_64\nQT_GCC_MAJOR_VERSION = 11\nQT_GCC_MINOR_VERSION = 2\nQT_CONFIG = shared\n")
        write(qt_bin / "Qt6Core.dll")
        if qmake:
            write(qt_bin / "qmake.exe")
        else:
            write(qt_bin.parent / "lib/cmake/Qt6Core/Qt6CoreConfig.cmake")
        compiler_bin = self.root / "compiler/bin"
        for name in ("g++.exe", "gcc.exe", "mingw32-make.exe"):
            write(compiler_bin / name)
        return qt_bin, Toolchain(compiler_bin, "x86_64", "11.2")

    def test_deep_probe_runs_generated_samples_and_records_scoped_evidence(self):
        qt_bin, compiler = self.probe_kit()
        commands = []
        def run(executable, **kwargs):
            commands.append((executable, kwargs))
            work = kwargs["working_directory"]
            if executable.name == "mingw32-make.exe":
                write(work / "out/probe.exe")
            return {"status": "exited", "exit_code": 0, "output": "ok", "duration": 0.1}
        with patch("deployment.tools.run_tool", side_effect=run), patch.dict(os.environ, {"QT_PLUGIN_PATH": "bad", "PATH": "bad"}):
            result = deep_probe_kit(qt_bin, compiler, modules=("Core", "Widgets", "Quick"))
        self.assertTrue(result["ok"])
        self.assertEqual(len(commands), 9)
        self.assertNotIn("bad", commands[0][1]["environment"]["PATH"])
        status = compatibility_status(qt_bin, compiler, result)
        self.assertEqual(status["run_verified"], ["Core", "Quick", "Widgets"])
        self.assertEqual(compatibility_status(qt_bin, compiler)["status"], "paired")
        self.assertEqual(compatibility_status(qt_bin, compiler, {**result, "key": "stale"})["run_verified"], [])

    def test_deep_probe_cmake_only_kit_builds_quick_and_failed_run_is_not_verified(self):
        qt_bin, compiler = self.probe_kit(qmake=False)
        cmake_tool = write(self.root / "tools/cmake.exe")
        def run(executable, **kwargs):
            if "--build" in kwargs.get("arguments", ()):
                self.assertIn("Qt6::Quick", (kwargs["working_directory"] / "CMakeLists.txt").read_text())
                write(kwargs["working_directory"] / "out/probe.exe")
            return {"status": "failed" if executable.name == "probe.exe" else "exited", "exit_code": 2 if executable.name == "probe.exe" else 0, "output": "", "duration": 0.1}
        with patch("deployment.tools.run_tool", side_effect=run), patch("build.preflight._find_tool", side_effect=lambda name, _: cmake_tool if name == "cmake.exe" else None):
            result = deep_probe_kit(qt_bin, compiler, modules=("Quick",))
            self.assertEqual(compatibility_status(qt_bin, compiler, result)["status"], "build_verified")
        self.assertFalse(result["ok"])

    def test_verification_evidence_expires_when_kit_or_compiler_files_change(self):
        from toolchains.probes import compatibility_key
        qt_bin, compiler = self.probe_kit()
        key = compatibility_key(qt_bin, compiler)
        evidence = {"key": key, "modules": {"Core": {"compiled": True, "started": True}}}
        self.assertEqual(compatibility_key(qt_bin, compiler), key)
        self.assertEqual(compatibility_status(qt_bin, compiler, evidence)["status"], "run_verified")
        write(qt_bin / "Qt6Core.dll", "updated runtime, same version and path")
        self.assertEqual(compatibility_status(qt_bin, compiler, evidence)["status"], "paired")
        key = compatibility_key(qt_bin, compiler)
        evidence["key"] = key
        self.assertEqual(compatibility_status(qt_bin, compiler, evidence)["status"], "run_verified")
        write(compiler.directory / "g++.exe", "updated compiler")
        self.assertEqual(compatibility_status(qt_bin, compiler, evidence)["status"], "paired")

    def test_probe_does_not_certify_a_toolchain_changed_during_the_check(self):
        qt_bin, compiler = self.probe_kit()
        def run(executable, **kwargs):
            if executable.name == "mingw32-make.exe":
                write(kwargs["working_directory"] / "out/probe.exe")
            if executable.name == "probe.exe":
                write(compiler.directory / "g++.exe", "changed during startup")
            return {"status": "exited", "exit_code": 0, "output": "", "duration": 0.1}
        with patch("deployment.tools.run_tool", side_effect=run):
            result = deep_probe_kit(qt_bin, compiler)
        self.assertFalse(result["ok"])
        self.assertFalse(result["key"])
        self.assertEqual(compatibility_status(qt_bin, compiler, result)["status"], "paired")

    def test_deep_probe_cancellation_precedes_temp_build(self):
        qt_bin, compiler = self.probe_kit()
        def stop():
            raise InterruptedError("stop")
        with patch("deployment.tools.run_tool") as run, self.assertRaises(InterruptedError):
            deep_probe_kit(qt_bin, compiler, cancel_check=stop)
        run.assert_not_called()

    def test_package_manager_suggestions_are_explicit_existing_dll_folders(self):
        project = write(self.root / "project/CMakeLists.txt")
        vcpkg = write(project.parent / "vcpkg_installed/x64-windows/bin/opencv.dll")
        conan = write(self.root / "conan-cache/package/bin/third.dll")
        write(project.parent / "build/generators/pkg-release-data.cmake", f'set(PKG_BIN_DIRS_RELEASE "{conan.parent.as_posix()}")\n')
        prefix = write(self.root / "prefix/bin/extra.dll")
        write(project.parent / "build/CMakeCache.txt", f"CMAKE_PREFIX_PATH:PATH={prefix.parent.parent.as_posix()}\n")
        self.assertEqual(set(dependency_suggestions(project)), {str(path.parent) for path in (vcpkg, conan, prefix)})
        self.assertFalse((project.parent / "output").exists())

    def test_platform_stage_timeout_uses_existing_cancel_path_and_retains_failure(self):
        project = write(self.root / "project/CMakeLists.txt")
        qt_bin = self.root / "Qt/bin"
        qt_bin.mkdir(parents=True)
        environment = {"ok": True, "host": "Windows", "tools": {"cmake": "cmake.exe"}, "environment": {}}
        ticks = [0]
        def run(command, cwd, env, check, log, idle):
            ticks[0] = 10
            check()
        with patch.object(platforms, "inspect_platform_environment", return_value=environment), patch.object(platforms, "_run", side_effect=run), patch.object(platforms.time, "monotonic", side_effect=lambda: ticks[0]):
            with self.assertRaisesRegex(TimeoutError, "stage time"):
                platforms.run_platform_job(project, qt_bin, self.root / "output", options=BuildOptions(backend="android", stage_timeout=1), log=lambda _: None)
        self.assertTrue(list((self.root / "output").glob(".qt-platform-*/QtPackageTool-platform-report.json")))

    def test_platform_preflight_rejects_windows_only_policies(self):
        project = write(self.root / "app.pro")
        qt_bin = self.root / "Qt/bin"
        qt_bin.mkdir(parents=True)
        report = platforms.inspect_platform_environment(project, qt_bin, BuildOptions(backend="wasm", sign_thumbprint="ABC", runtime_policy="redist"), {})
        self.assertTrue(any("sign_thumbprint" in issue and "runtime_policy" in issue for issue in report["issues"]))

    def test_platform_filters_cannot_remove_native_entry_points(self):
        from deployment.artifacts import prepare_package
        package = self.root / "package"
        binary = write(package / "bin/app", "\x7fELFdata")
        protected = platforms._protected_runtime_files(package, "linux", None)
        with self.assertRaisesRegex(ValueError, "required or runtime-sensitive"):
            prepare_package(package, BuildOptions(backend="linux", exclude_patterns=("bin/app",)), protected_files=protected)
        self.assertTrue(binary.exists())

    def test_native_filter_and_symbol_archive_publish_without_overwriting_old_files(self):
        project = write(self.root / "project/CMakeLists.txt")
        qt_bin = self.root / "Qt/bin"
        qt_bin.mkdir(parents=True)
        output = self.root / "output"
        old = write(output / "sample-symbols.zip", "old archive")
        environment = {"ok": True, "host": "Linux", "tools": {"cmake": "cmake.exe"}, "environment": {}}
        def run(command, cwd, env, check, log, idle):
            if "--install" in command:
                package = Path(command[command.index("--prefix") + 1])
                write(package / "bin/app", "\x7fELFdata")
                write(package / "debug.pdb", "symbols")
                write(package / "notes.txt", "not needed")
            return "statically linked" if command[0].endswith("ldd") else ""
        with patch.object(platforms, "inspect_platform_environment", return_value=environment), patch.object(platforms, "_run", side_effect=run), patch.object(platforms, "_find", return_value=Path("ldd")):
            published = platforms.run_platform_job(project, qt_bin, output,
                options=BuildOptions(backend="linux", package_name="sample", exclude_patterns=("notes.txt",), archive_symbols=True), log=lambda _: None)
        self.assertTrue((published / "bin/app").exists())
        self.assertFalse((published / "notes.txt").exists())
        self.assertFalse((published / "debug.pdb").exists())
        self.assertEqual(old.read_text(), "old archive")
        metadata = json.loads((published / "QtPackageTool-platform-report.json").read_text())
        archive = output / metadata["preparation"]["symbols"]
        self.assertNotEqual(archive, old)
        self.assertTrue(archive.is_file())
        self.assertTrue(archive.with_name(archive.name + ".sha256").is_file())

    def test_platform_publication_retries_transient_windows_locks(self):
        package = self.root / "staging"
        write(package / "app", "binary")
        output = self.root / "output"
        output.mkdir()
        original, calls = Path.rename, []
        def rename(source, destination):
            calls.append(destination)
            if len(calls) < 3:
                error = OSError("temporary sharing lock")
                error.winerror = 32
                raise error
            return original(source, destination)
        with patch.object(Path, "rename", autospec=True, side_effect=rename), patch.object(platforms.time, "sleep"):
            published = platforms._publish(package, output, "app-linux")
        self.assertEqual(len(calls), 3)
        self.assertEqual((published / "app").read_text(), "binary")


if __name__ == "__main__":
    unittest.main()
