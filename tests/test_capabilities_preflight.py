# SPDX-License-Identifier: GPL-3.0-or-later

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from build.preflight import preflight
from deployment.qt_dependencies import discover_qt_dependencies, qt_core_binary, qt_debug_runtime
from toolchains.capabilities import inspect_kit, probe_kit
from toolchains.discovery import discover_toolchains, msvc_environment_command, msvc_toolchains, qt_toolchain, toolchains_from_data, toolchains_to_data
from toolchains.models import CLANG_CL, MSVC, Toolchain, matching_compiler


def write(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class CapabilitiesPreflightTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def kit(self, version="6.5.3", linkage="shared", qmake=True, deploy=True):
        kit = self.root / "Qt" / version / "mingw_64"
        config = f"QT_VERSION = {version}\nQT_ARCH = x86_64\nQT_GCC_MAJOR_VERSION = 11\nQT_GCC_MINOR_VERSION = 2\nQT_CONFIG = {linkage}\n"
        write(kit / "mkspecs/qconfig.pri", config)
        (kit / "bin").mkdir()
        if qmake:
            write(kit / "bin/qmake.exe")
        if deploy:
            write(kit / "bin/windeployqt.exe")
        if linkage == "shared":
            write(kit / f"bin/Qt{version[0]}Core.dll")
            write(kit / f"bin/Qt{version[0]}Cored.dll")
        else:
            write(kit / f"lib/libQt{version[0]}Core.a")
        return kit / "bin"

    def compiler(self):
        directory = self.root / "Qt/Tools/mingw1120_64/bin"
        for name in ("gcc.exe", "g++.exe", "mingw32-make.exe"):
            write(directory / name)
        return Toolchain(directory, "x86_64", "11.2")

    def test_cmake_only_and_static_kits_are_discovered_and_cached_passively(self):
        qt_bin = self.kit(qmake=False, deploy=False, linkage="static")
        write(qt_bin.parent / "lib/cmake/Qt6Core/Qt6CoreConfig.cmake")
        self.compiler()
        write(self.root / "Qt/Tools/mingw1120_64/lib/gcc/x86_64-w64-mingw32/11.2.0/version")
        with patch("toolchains.discovery.subprocess.run", side_effect=AssertionError("Discovery executed a tool")):
            kits, compilers = discover_toolchains(str(self.root / "Qt"))
        self.assertEqual(len(kits), 1)
        capability = inspect_kit(qt_bin)
        self.assertTrue(capability.can_cmake)
        self.assertFalse(capability.can_qmake)
        self.assertTrue(capability.can_deploy)
        self.assertEqual(capability.linkage, "static")
        restored, _ = toolchains_from_data(toolchains_to_data(kits, compilers))
        self.assertEqual(restored, kits)

    def test_qt4_version_bin_is_discovered_from_the_installation_root(self):
        qt_bin = self.root / "Qt/4.8.7/bin"
        write(qt_bin / "qmake.exe")
        write(qt_bin / "QtCore4.dll")
        write(qt_bin.parent / "mkspecs/qconfig.pri", "QT_VERSION = 4.8.7\nQT_ARCH = i386\nQT_CONFIG = shared\n")
        with patch("toolchains.discovery.subprocess.run", side_effect=AssertionError("Discovery executed a tool")):
            kits, _ = discover_toolchains(str(self.root / "Qt"))
        self.assertIn(qt_bin, [kit.directory for kit in kits.values()])

    def test_legacy_qt_version_is_read_from_headers_without_windeployqt(self):
        qt_bin = self.root / "Qt/4.8.7/mingw_32/bin"
        write(qt_bin / "qmake.exe")
        write(qt_bin / "QtCore4.dll")
        write(qt_bin.parent / "include/QtCore/qglobal.h", '#define QT_VERSION_STR "4.8.7"\n')
        capability = inspect_kit(qt_bin)
        self.assertEqual((capability.major, capability.version, capability.arch), (4, "4.8.7", "x86"))
        self.assertIn("QtCore", capability.modules)
        self.assertTrue(capability.can_deploy)

    def test_cmake_config_can_identify_custom_installation_without_qconfig(self):
        qt_bin = self.root / "custom SDK/bin"
        qt_bin.mkdir(parents=True)
        write(qt_bin.parent / "lib/cmake/Qt6Core/Qt6CoreConfigVersion.cmake", 'set(PACKAGE_VERSION "6.8.3")\n')
        write(qt_bin.parent / "lib/cmake/Qt6Core/Qt6CoreConfigExtras.cmake", 'set(QT_TARGET_ARCH "arm64")\nset(QT_QMAKE_TARGET_MKSPEC win32-msvc)\n')
        capability = inspect_kit(qt_bin)
        self.assertEqual((capability.version, capability.arch, capability.compiler_kind), ("6.8.3", "arm64", MSVC))
        self.assertTrue(capability.can_cmake)
        self.assertEqual(qt_toolchain(qt_bin).arch, "arm64")

    def test_mobile_kits_are_identified_but_excluded_from_desktop_discovery(self):
        qt_bin = self.root / "Qt/6.5.3/android_arm64_v8a/bin"
        write(qt_bin / "qmake.exe")
        write(qt_bin.parent / "mkspecs/qconfig.pri", "QT_VERSION = 6.5.3\nQT_ARCH = arm64\nQMAKE_XSPEC = android-clang\n")
        self.assertEqual(inspect_kit(qt_bin).platform, "android")
        kits, _ = discover_toolchains(str(self.root / "Qt"))
        self.assertEqual(kits, {})
        project = write(self.root / "app.pro")
        report = preflight(project, qt_bin, None, self.root / "out")
        self.assertIn("kit.platform", [issue.code for issue in report.errors])

    def test_deployment_does_not_require_qmake_or_a_compiler(self):
        qt_bin = self.kit(qmake=False)
        project = write(self.root / "app.exe")
        with patch("deployment.pe.read_pe_imports", return_value=(0x8664, ["Qt6Core.dll"])):
            report = preflight(project, qt_bin, None, self.root / "out", options=SimpleNamespace(mode="deploy"))
        self.assertTrue(report.ok, report.format_text())
        self.assertNotIn("compiler.missing", [issue.code for issue in report.issues])
        self.assertNotIn("qmake.missing", [issue.code for issue in report.issues])
        self.assertFalse((self.root / "out").exists())

    def test_preflight_reports_abi_mode_and_resource_collisions_together(self):
        qt_bin = self.kit()
        (qt_bin / "Qt6Cored.dll").unlink()
        (qt_bin / "Qt6Core.dll").unlink()
        project = write(self.root / "app.pro")
        first = write(self.root / "first.txt")
        second = write(self.root / "second.txt")
        wrong = Toolchain(self.compiler().directory, "x86", "11.2")
        report = preflight(
            project, qt_bin, wrong, self.root / "out", options={"configuration": "Debug"},
            external_sources=[{"Source": str(first), "Destination": "/settings.ini"}, {"Source": str(second), "Destination": "/SETTINGS.ini"}],
        )
        self.assertFalse(report.ok)
        self.assertTrue({"compiler.incompatible", "runtime.configuration", "resources.collision"} <= {issue.code for issue in report.errors})
        self.assertFalse(report.to_dict()["ok"])

    def test_static_preflight_skips_shared_runtime_and_deployment_tool_requirements(self):
        qt_bin = self.kit(linkage="static", deploy=False)
        project = write(self.root / "app.pro")
        report = preflight(project, qt_bin, self.compiler(), self.root / "out")
        self.assertTrue(report.ok, report.format_text())
        self.assertIn("qt.static_plugins", [issue.code for issue in report.issues])

    def test_clang_cl_pairs_with_msvc_abi_without_displacing_native_compiler(self):
        kit = Toolchain(self.root / "Qt/bin", "x86_64", kind=MSVC, msvc="19.29")
        native = Toolchain(self.root / "VS", "x86_64", kind=MSVC, msvc="19.38")
        clang = Toolchain(self.root / "VS", "x86_64", kind=CLANG_CL, msvc="19.38", executable="C:/LLVM/bin/clang-cl.exe")
        self.assertTrue(kit.matches(clang))
        self.assertEqual(matching_compiler(kit, [clang, native]), native)
        self.assertFalse(kit.matches(Toolchain(self.root / "VS", "x86", kind=CLANG_CL, msvc="19.38")))

    def test_selected_tool_probes_have_timeouts_and_collect_supported_flags(self):
        qt_bin = self.kit()
        def run(*args, **kwargs):
            kwargs["stdout"].write(b"Qt tools 6.5.3\n--qmldir --release --debug\n")
            self.assertLessEqual(kwargs["timeout"], 30)
            return subprocess.CompletedProcess(args[0], 0)
        with patch("toolchains.capabilities.subprocess.run", side_effect=run) as queried:
            result = probe_kit(qt_bin)
        self.assertEqual(queried.call_count, 2)
        self.assertIn("--qmldir", result["windeployqt"]["options"])

    def test_module_names_ending_in_d_are_preserved(self):
        qt_bin = self.kit()
        write(qt_bin / "Qt6Gamepad.dll")
        self.assertIn("QtGamepad", inspect_kit(qt_bin).modules)
        self.assertNotIn("QtGamepa", inspect_kit(qt_bin).modules)

    def test_generic_headers_and_conditional_cmake_code_do_not_change_target(self):
        qt_bin = self.kit(version="5.15.2")
        write(qt_bin.parent / "mkspecs/qconfig.pri", "QT_VERSION = 5.15.2\nQT_ARCH = x86_64\nQT_CONFIG += shared release\n")
        write(qt_bin.parent / "include/QtCore/qglobal.h", "#ifdef QT_BOOTSTRAPPED\n#define QT_STATIC\n#endif\n")
        write(qt_bin.parent / "lib/cmake/Qt5Core/Qt5CoreConfigExtras.cmake", "if(ANDROID)\n include(AndroidMacros.cmake)\nendif()\nif(EMSCRIPTEN)\nendif()\n")
        capability = inspect_kit(qt_bin)
        self.assertEqual((capability.platform, capability.linkage), ("windows", "shared"))

    def test_qt4_dependency_names_modes_plugins_and_legacy_qml_imports(self):
        qt_bin = self.root / "Qt/4.8.7/mingw_32/bin"
        write(qt_bin / "qmake.exe")
        write(qt_bin / "QtCore4.dll")
        write(qt_bin / "QtCored4.dll")
        write(qt_bin / "QtGui4.dll")
        write(qt_bin / "QtGuid4.dll")
        write(qt_bin.parent / "plugins/imageformats/qjpeg4.dll")
        write(qt_bin.parent / "plugins/imageformats/qjpegd4.dll")
        write(qt_bin.parent / "imports/Qt/labs/shaders/qmldir", "plugin qmlshadersplugin\n")
        catalog = discover_qt_dependencies(qt_bin, {})
        self.assertIn("QtGui", catalog)
        self.assertNotIn("QtGuid", catalog)
        self.assertEqual(Path(catalog["QtGui"].build_entries(True)[0]["Source"]).name, "QtGuid4.dll")
        self.assertEqual(Path(catalog["imageformats/qjpeg4.dll"].build_entries(True)[0]["Source"]).name, "qjpegd4.dll")
        self.assertEqual(catalog["Qt.labs.shaders"].destination, "/imports/Qt/labs/shaders")
        self.assertEqual(qt_core_binary(qt_bin, True).name, "QtCored4.dll")
        self.assertTrue(qt_debug_runtime(qt_bin, False))

    def test_static_catalog_does_not_offer_host_qt_dlls_as_application_runtime(self):
        qt_bin = self.kit(linkage="static")
        write(qt_bin / "Qt6Core.dll")
        write(qt_bin / "Qt6Gui.dll")
        self.assertEqual(discover_qt_dependencies(qt_bin, {}), {})

    def test_target_listing_needs_no_deployer_or_mode_runtime(self):
        qt_bin = self.kit(deploy=False)
        (qt_bin / "Qt6Cored.dll").unlink()
        project = write(self.root / "app.pro")
        report = preflight(project, qt_bin, self.compiler(), self.root / "out",
                           options={"list_targets": True, "configuration": "Debug"})
        self.assertTrue(report.ok, report.format_text())

    def test_existing_executable_major_and_debug_mode_must_match_kit(self):
        qt_bin = self.kit()
        project = write(self.root / "app.exe")
        with patch("deployment.pe.read_pe_imports", return_value=(0x8664, ["Qt5Cored.dll"])):
            report = preflight(project, qt_bin, None, self.root / "out", options={"mode": "deploy"})
        self.assertTrue({"runtime.qt_version", "runtime.mode"} <= {issue.code for issue in report.errors})

    def test_static_executable_without_qt_imports_remains_deployable(self):
        qt_bin = self.kit(linkage="static", qmake=False, deploy=False)
        project = write(self.root / "app.exe")
        with patch("deployment.pe.read_pe_imports", return_value=(0x8664, ["KERNEL32.dll"])):
            report = preflight(project, qt_bin, None, self.root / "out", options={"mode": "deploy"})
        self.assertTrue(report.ok, report.format_text())
        self.assertIn("runtime.qt_unknown", [issue.code for issue in report.issues])

    def test_legacy_msvc_abi_is_not_paired_with_modern_visual_studio(self):
        qt_bin = self.root / "Qt/4.8.7/msvc2010/bin"
        write(qt_bin / "qmake.exe")
        write(qt_bin / "QtCore4.dll")
        kit = qt_toolchain(qt_bin)
        self.assertEqual(kit.msvc, "16")
        old = Toolchain(self.root / "VS2010/VC", "x86", kind=MSVC, msvc="16.0")
        modern = Toolchain(self.root / "VS2022/VC", "x86", kind=MSVC, msvc="19.38")
        # Directory name has no architecture metadata: use the known target.
        legacy = Toolchain(kit.directory, "x86", kind=MSVC, msvc=kit.msvc)
        self.assertTrue(legacy.matches(old))
        self.assertFalse(legacy.matches(modern))
        self.assertEqual(matching_compiler(legacy, [modern, old]), old)
        self.assertFalse(Toolchain(kit.directory, "x86", kind=MSVC, msvc="18").matches(old))

    def test_release_only_qt_can_build_debug_application(self):
        qt_bin = self.kit()
        (qt_bin / "Qt6Cored.dll").unlink()
        project = write(self.root / "app.pro")
        report = preflight(project, qt_bin, self.compiler(), self.root / "out", options={"configuration": "Debug"})
        self.assertTrue(report.ok, report.format_text())
        self.assertIn("runtime.release_only", [issue.code for issue in report.issues])

    def test_legacy_visual_studio_layout_and_environment_arguments(self):
        installation = self.root / "Microsoft Visual Studio 10.0"
        write(installation / "VC/vcvarsall.bat")
        write(installation / "VC/bin/cl.exe")
        write(installation / "VC/bin/amd64/cl.exe")
        with patch("toolchains.discovery.host_architecture", return_value="x86_64"), patch(
            "toolchains.discovery.win32api.GetFileVersionInfo", side_effect=OSError("synthetic tool")
        ):
            compilers = msvc_toolchains([(installation, "Visual Studio 2010")])
            browsed, selected_compilers = discover_toolchains(str(installation))
        self.assertEqual({(compiler.arch, compiler.msvc) for compiler in compilers}, {("x86", "16.0"), ("x86_64", "16.0")})
        self.assertFalse(browsed)
        self.assertEqual({(compiler.directory, compiler.arch, compiler.msvc) for compiler in selected_compilers if compiler.kind == MSVC},
                         {(compiler.directory, compiler.arch, compiler.msvc) for compiler in compilers})
        native = next(compiler for compiler in compilers if compiler.arch == "x86_64")
        _, command, _ = msvc_environment_command(native)
        self.assertIn('" amd64', command)
    def test_static_linkage_survives_later_qconfig_appends(self):
        qt_bin = self.kit(linkage="static", deploy=False)
        with (qt_bin.parent / "mkspecs/qconfig.pri").open("a", encoding="utf-8") as stream:
            stream.write("QT_CONFIG += release\n")
        self.assertEqual(inspect_kit(qt_bin).linkage, "static")


if __name__ == "__main__":
    unittest.main()
