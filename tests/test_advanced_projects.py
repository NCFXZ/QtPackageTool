# SPDX-License-Identifier: GPL-3.0-or-later

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from build import cmake, qmake
from build.options import BuildOptions
from toolchains.models import Toolchain


def write(path: Path, contents: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    return path


class AdvancedProjectTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.build = self.root / "build"
        self.build.mkdir()
        self.output = self.root / "output"
        self.output.mkdir()
        self.project = write(self.root / "project" / "CMakeLists.txt")
        self.qt_bin = self.root / "Qt" / "6.5.3" / "bin"
        self.compiler = Toolchain(self.root / "compiler" / "bin", "x86_64")

    def reply(self, *, configuration="Release"):
        reply = self.build / ".cmake" / "api" / "v1" / "reply"
        write(reply / "index-1.json", json.dumps({"objects": [{"kind": "codemodel", "jsonFile": "codemodel.json"}]}))
        names = []
        for name, kind, path in (("app", "EXECUTABLE", "bin/app.exe"), ("helper", "EXECUTABLE", "tools/helper.exe"),
                                 ("plugin", "MODULE_LIBRARY", "plugins/plugin.dll")):
            names.append({"jsonFile": name + ".json"})
            write(reply / (name + ".json"), json.dumps({"name": name, "type": kind, "artifacts": [{"path": path}]}))
        write(reply / "codemodel.json", json.dumps({"configurations": [{"name": configuration, "projects": [{"name": "app"}], "targets": names}]}))

    def test_options_round_trip_and_invalid_configuration(self):
        value = BuildOptions(targets=("app", "helper"), configuration="RelWithDebInfo", cmake_arguments=("-DUSE_SQL=ON",), list_targets=True)
        self.assertEqual(BuildOptions.from_dict(json.loads(json.dumps(value.to_dict()))), value)
        for bad in ({"configuration": "Profile"}, {"mode": "shell"}, {"targets": "app"}, {"smoke_timeout": float("inf")}, {"smoke_test": "yes"}, {"unknown": True}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                BuildOptions.from_dict(bad)

    def test_preset_keeps_its_generator_toolchain_and_third_party_prefix(self):
        write(self.qt_bin.parent / "lib" / "cmake" / "Qt6" / "Qt6Config.cmake")
        options = BuildOptions(preset="release-vcpkg", configuration="RelWithDebInfo")
        args = cmake.configure_arguments(self.project, self.build, self.qt_bin, self.compiler, True, self.root / "ninja.exe", options)
        self.assertEqual(args[args.index("--preset") + 1], "release-vcpkg")
        self.assertEqual(args[args.index("-B") + 1], str(self.build))
        self.assertNotIn("-G", args)
        self.assertFalse(any("CMAKE_CXX_COMPILER=" in value or "CMAKE_PREFIX_PATH=" in value for value in args))
        self.assertIn(f"-DQt6_DIR={(self.qt_bin.parent / 'lib/cmake/Qt6').as_posix()}", args)
        self.assertIn("-DCMAKE_BUILD_TYPE=RelWithDebInfo", args)

    def test_custom_prefix_keeps_selected_qt_first_and_toolchain_is_relative_to_project(self):
        toolchain = write(self.project.parent / "toolchains" / "custom.cmake")
        options = BuildOptions(toolchain_file="toolchains/custom.cmake", cmake_arguments=("-D", "CMAKE_PREFIX_PATH:PATH=C:/third party;C:/extra"))
        args = cmake.configure_arguments(self.project, self.build, self.qt_bin, self.compiler, True, None, options)
        self.assertIn(f"-DCMAKE_PREFIX_PATH={self.qt_bin.parent.as_posix()};C:/third party;C:/extra", args)
        self.assertIn(f"-DCMAKE_TOOLCHAIN_FILE={toolchain.as_posix()}", args)
        self.assertFalse(any("CMAKE_CXX_COMPILER=" in value for value in args))

    def test_configure_rejects_tree_redirect_and_command_switches(self):
        for values in (("-B", "outside"), ("-Boutside",), ("-Soutside",), ("--install", "elsewhere"), ("-P", "script.cmake"), ("../source",)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                cmake.configure_arguments(self.project, self.build, self.qt_bin, self.compiler, True, None, BuildOptions(cmake_arguments=values))

    def test_cmake_lists_and_selects_multiple_executables_in_user_order(self):
        self.reply()
        self.assertEqual(list(cmake.list_targets(self.build)), ["app", "helper"])
        selected = cmake.read_codemodel(self.build, True, BuildOptions(targets=("helper", "app")))
        self.assertEqual(selected.target, "helper")
        self.assertEqual(list(selected.executables), ["helper", "app"])
        self.assertEqual(selected.build_targets, ["helper", "app", "plugin"])
        self.assertEqual(selected.available_targets, ("app", "helper"))
        with self.assertRaisesRegex(ValueError, "Unknown CMake executable targets"):
            cmake.read_codemodel(self.build, True, BuildOptions(targets=("test",)))

    def test_cmake_never_silently_uses_a_different_configuration(self):
        self.reply(configuration="Release")
        with self.assertRaisesRegex(ValueError, "requested build configuration"):
            cmake.read_codemodel(self.build, False)

    def test_qmake_subdirs_use_evaluated_makefiles_and_keep_root_makefile(self):
        write(self.build / "Makefile", "SUBTARGETS = sub-ui sub-helper sub-plugin\n")
        for directory, name, suffix in (("ui", "app", "exe"), ("tools/helper", "helper", "exe"), ("plugin", "plugin", "dll")):
            child = self.build / directory
            write(child / "Makefile", f"DESTDIR_TARGET = release/{name}.{suffix}\n")
            write(child / ".qt-settings-", "release\nC:/project/qml\n")
            write(child / ".qt-project-", str(self.project.parent / directory / (name + ".pro")))
        targets = qmake.read_targets(self.build, self.output, True)
        self.assertEqual({target.name for target in targets}, {"app", "helper"})
        self.assertTrue(all(target.makefile == self.build / "Makefile" for target in targets))
        selected = qmake.read_targets(self.build, self.output, True, BuildOptions(targets=("helper",)))
        self.assertEqual(selected[0].artifact, Path("tools/helper/release/helper.exe"))
        self.assertEqual(selected[0].project_file, self.project.parent / "tools/helper/helper.pro")
        self.assertEqual({target.kind for target in qmake.read_artifacts(self.build, self.output, True)}, {"executable", "library"})

    def test_qmake_subproject_mode_conflict_and_escape_are_rejected(self):
        write(self.build / "Makefile", "SUBTARGETS = sub-app\n")
        child = self.build / "app"
        write(child / "Makefile", "DESTDIR_TARGET = release/app.exe\n")
        write(child / ".qt-settings-", "debug\n")
        with self.assertRaisesRegex(ValueError, "conflicts"):
            qmake.read_targets(self.build, self.output, True)
        write(child / ".qt-settings-", "release\n")
        write(child / "Makefile", "DESTDIR_TARGET = ../../outside.exe\n")
        with self.assertRaises(ValueError):
            qmake.read_targets(self.build, self.output, True)

    def test_legacy_qmake_uses_no_modern_pri_functions_and_reads_make_variables(self):
        project = write(self.project.parent / "legacy.pro")
        args = qmake.configure_arguments(project, self.build, True, qt_major=4)
        self.assertIn("DESTDIR=$$OUT_PWD/.qt-deployment", args)
        self.assertFalse((self.build / ".qt-shadow.pri").exists())
        write(self.build / "Makefile", "DESTDIR = .qt-deployment\nTARGET = app.exe\nDESTDIR_TARGET = $(DESTDIR)/$(TARGET)\n")
        target = qmake.read_target(self.build, self.output, True)
        self.assertEqual(target.artifact, Path(".qt-deployment/app.exe"))

    def test_qmake_arguments_cannot_override_output_but_allow_variables(self):
        project = write(self.project.parent / "app.pro")
        for values in (("DESTDIR=C:/outside",), ("-o", "outside"), ("other.pro",)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                qmake.configure_arguments(project, self.build, True, BuildOptions(qmake_arguments=values))
        args = qmake.configure_arguments(project, self.build, True, BuildOptions(qmake_arguments=("CONFIG+=console", "DEFINES+=USE_SQL")))
        self.assertIn("DEFINES+=USE_SQL", args)
        self.assertTrue(any(value.startswith('include("') for value in args))

    def test_qmake_plugins_keep_evaluated_relative_directories_but_shared_libraries_do_not(self):
        write(self.build / "Makefile", "SUBTARGETS = plugin shared\n")
        for name, defines in (("plugin", "-DQT_PLUGIN -DQT_NO_DEBUG"), ("shared", "-DQT_NO_DEBUG")):
            child = self.build / name
            write(child / "Makefile", f"DEFINES = {defines}\nDESTDIR_TARGET = plugins/widgets/{name}.dll\n")
            write(child / ".qt-settings-", "release\n")
        artifacts = {item.name: item for item in qmake.read_artifacts(self.build, self.output, True)}
        self.assertEqual(artifacts["plugin"].deployment_relative, Path("plugins/widgets/plugin.dll"))
        self.assertIsNone(artifacts["shared"].deployment_relative)

    def test_redirected_qmake_plugin_preserves_only_a_proven_plugins_directory(self):
        build = self.output / ".qt-build"
        write(build / "Makefile", "SUBTARGETS = plugin\n")
        child = build / "plugin"
        write(child / "Makefile", "DEFINES = /DQT_PLUGIN\nDESTDIR_TARGET = .qt-deployment/plugin.dll\n")
        write(child / ".qt-settings-", "release\n")
        metadata = write(child / ".qt-destdir-", "../app/release/plugins/widgets\n")
        artifacts = qmake.read_artifacts(build, self.output, True)
        self.assertEqual(artifacts[0].deployment_relative, Path("plugins/widgets/plugin.dll"))
        metadata.write_text("../../other-package/plugins/widgets\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "outside this build"):
            qmake.read_artifacts(build, self.output, True)
        metadata.write_text("../app/release/custom-folder\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Cannot infer"):
            qmake.read_artifacts(build, self.output, True)


if __name__ == "__main__":
    unittest.main()
