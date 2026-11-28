# SPDX-License-Identifier: GPL-3.0-or-later

"""Build fresh trusted Qt projects and verify enhanced user-project features.

All generated projects, packages and evidence remain in a unique logs/features-*
directory. This script creates installers but never installs or launches them.
"""

import argparse
import json
import subprocess
import sys
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app.cli import run_job
from build.options import BuildOptions
from deployment.artifacts import create_artifact, find_iscc
from deployment.smoke import controlled_environment
from toolchains.capabilities import inspect_kit


CORE_SOURCE = '''#include <QCoreApplication>
#include <QDebug>
int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    qInfo() << "Qt Package Tool feature acceptance";
    return 0;
}
'''

WIDGET_SOURCE = '''#include <QApplication>
#include <QWidget>
int main(int argc, char **argv) {
    QApplication app(argc, argv);
    QWidget widget;
    return widget.size().isValid() ? 0 : 2;
}
'''

QML_SOURCE = '''#include <QGuiApplication>
#include <QQmlApplicationEngine>
int main(int argc, char **argv) {
    QGuiApplication app(argc, argv);
    QQmlApplicationEngine engine(QUrl("qrc:/Main.qml"));
    return engine.rootObjects().isEmpty() ? 2 : 0;
}
'''


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def projects(root: Path, major: int) -> dict[str, Path]:
    qmake = root / "qmake"
    write(qmake / "main.cpp", CORE_SOURCE)
    qmake_file = write(qmake / "probe.pro", "TARGET = probe\nQT += core\nQT -= gui\nCONFIG += console c++17\nCONFIG -= app_bundle\nSOURCES += main.cpp\n")
    cmake = root / "cmake"
    write(cmake / "main.cpp", CORE_SOURCE)
    cmake_prefix = f"cmake_minimum_required(VERSION 3.16)\nproject(probe LANGUAGES CXX)\nset(CMAKE_CXX_STANDARD 17)\nfind_package(Qt{major} REQUIRED COMPONENTS Core)\n"
    cmake_file = write(cmake / "CMakeLists.txt", cmake_prefix + f"add_executable(probe main.cpp)\ntarget_link_libraries(probe PRIVATE Qt{major}::Core)\n")
    multi = root / "multi"
    write(multi / "main.cpp", CORE_SOURCE)
    multi_file = write(multi / "CMakeLists.txt", cmake_prefix + f"foreach(name probe helper)\n add_executable(${{name}} main.cpp)\n target_link_libraries(${{name}} PRIVATE Qt{major}::Core)\nendforeach()\n")
    subdirs = root / "subdirs"
    subdirs_file = write(subdirs / "bundle.pro", "TEMPLATE = subdirs\nSUBDIRS = first helper\n")
    for name in ("first", "helper"):
        write(subdirs / name / "main.cpp", CORE_SOURCE)
        write(subdirs / name / f"{name}.pro", f"TARGET = {name}\nQT += core\nQT -= gui\nCONFIG += console c++17\nSOURCES += main.cpp\n")
    preset = root / "preset-install"
    write(preset / "main.cpp", CORE_SOURCE)
    write(preset / "config.txt", "preset-install-acceptance\n")
    preset_file = write(preset / "CMakeLists.txt", cmake_prefix + f'''if(NOT FEATURE_VALUE STREQUAL "preset_value")
 message(FATAL_ERROR "The configure preset cache variable was lost")
endif()
add_executable(probe main.cpp)
target_link_libraries(probe PRIVATE Qt{major}::Core)
install(TARGETS probe RUNTIME DESTINATION bin)
install(FILES config.txt DESTINATION share)
''')
    write(preset / "CMakePresets.json", json.dumps({"version": 3, "configurePresets": [{"name": "feature-release", "generator": "Ninja", "cacheVariables": {"FEATURE_VALUE": "preset_value"}}]}, indent=2))
    widgets = root / "widgets"
    write(widgets / "main.cpp", WIDGET_SOURCE)
    widgets_file = write(widgets / "widgets.pro", "TARGET = widgets\nQT += widgets\nCONFIG += c++17\nSOURCES += main.cpp\n")
    quick = root / "quick"
    write(quick / "main.cpp", QML_SOURCE)
    write(quick / "Main.qml", "import QtQuick 2.15\nItem { width: 80; height: 60 }\n")
    write(quick / "qml.qrc", '<RCC><qresource prefix="/"><file>Main.qml</file></qresource></RCC>\n')
    quick_file = write(quick / "quick.pro", "TARGET = quick\nQT += quick qml\nCONFIG += c++17\nSOURCES += main.cpp\nRESOURCES += qml.qrc\n")
    broken = root / "broken"
    write(broken / "main.cpp", "int main() { this_will_not_compile; }\n")
    broken_file = write(broken / "broken.pro", "TARGET = broken\nQT += core\nQT -= gui\nSOURCES += main.cpp\n")
    plugin = root / "plugin-project"
    plugin_file = write(plugin / "bundle.pro", "TEMPLATE = subdirs\nSUBDIRS = plugin app\napp.depends = plugin\n")
    write(plugin / "plugin/plugin.pro", "TEMPLATE = lib\nCONFIG += plugin c++17\nTARGET = feature_plugin\nQT += core\nQT -= gui\nDESTDIR = $$OUT_PWD/plugins/widgets\nSOURCES += plugin.cpp\n")
    write(plugin / "plugin/plugin.cpp", '''#include <QObject>
class FeaturePlugin : public QObject {
    Q_OBJECT
    Q_PLUGIN_METADATA(IID "org.qtpackagetool.FeatureProbe")
public:
    FeaturePlugin() { setObjectName("QtPackageToolFeaturePlugin"); }
};
#include "plugin.moc"
''')
    write(plugin / "app/app.pro", "TARGET = plugin_host\nQT += core\nQT -= gui\nCONFIG += console c++17\nSOURCES += main.cpp\n")
    write(plugin / "app/main.cpp", '''#include <QCoreApplication>
#include <QDir>
#include <QPluginLoader>
#include <QDebug>
int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    QDir directory(QCoreApplication::applicationDirPath() + "/plugins/widgets");
    const auto plugins = directory.entryList({"*.dll"}, QDir::Files);
    if (plugins.size() != 1) { qCritical() << "Unexpected plugins" << plugins; return 2; }
    QPluginLoader loader(directory.filePath(plugins.first()));
    QObject *plugin = loader.instance();
    if (!plugin) { qCritical() << loader.errorString(); return 3; }
    if (plugin->objectName() != "QtPackageToolFeaturePlugin") return 4;
    qInfo() << "QPluginLoader loaded the deployed plugin" << plugin->objectName();
    return 0;
}
''')
    return {"qmake": qmake_file, "cmake": cmake_file, "multi": multi_file, "subdirs": subdirs_file,
            "preset_install": preset_file, "widgets": widgets_file, "qml": quick_file, "failure": broken_file,
            "plugin": plugin_file}


def launch(executable: Path) -> dict:
    result = subprocess.run([str(executable)], cwd=executable.parent,
                            env=controlled_environment(executable), capture_output=True, timeout=15,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError(f"Package did not start with controlled PATH: {executable.name}, code {result.returncode}\n{output[-4000:]}")
    return {"name": executable.name, "exit_code": result.returncode, "output": output[-10000:]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qt", default="C:/Qt/6.5.3/mingw_64/bin")
    parser.add_argument("--compiler")
    parser.add_argument("--cases", default="core,multi,subdirs,preset_install,deploy_zip,inno,widgets,qml,targets,failure,plugin")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--iscc", type=Path)
    args = parser.parse_args(argv)
    qt = Path(args.qt).resolve()
    if qt.name.casefold() != "bin":
        qt /= "bin"
    capability = inspect_kit(qt)
    if capability.platform != "windows" or capability.major not in (5, 6):
        parser.error("This acceptance script requires an installed Windows desktop Qt 5 or Qt 6 kit.")
    work = ROOT / "logs" / f"features-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    work.mkdir(parents=True)
    from loguru import logger
    logger.remove()
    logger.add(str(work / "internal.log"), encoding="utf-8")
    project = projects(work / "projects", capability.major)
    selected = set(args.cases.split(","))
    known = {"core", "multi", "subdirs", "preset_install", "deploy_zip", "inno", "widgets", "qml", "targets", "failure", "plugin"}
    if selected - known:
        parser.error("Unknown cases: " + ", ".join(sorted(selected - known)))
    evidence = {"qt": str(qt), "capabilities": capability.to_dict(), "host": sys.platform, "cases": [], "limitations": ["Developer-machine source acceptance; not an installed-tool or clean-Windows acceptance."]}
    packages = {}

    def save():
        evidence["ok"] = all(case["status"] != "failed" for case in evidence["cases"])
        evidence["complete"] = all(case["status"] == "passed" for case in evidence["cases"])
        (work / "result.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")

    def build(name, source, options, *, expected_failure=False):
        started = time.monotonic()
        entry = {"name": name, "status": "failed"}
        print(f"Running {name}", flush=True)
        try:
            with (work / f"{name}.log").open("w", encoding="utf-8") as output:
                result = run_job({"project": str(source), "qt": str(qt), "output": str(work / "outputs" / name),
                                  "compiler": args.compiler, "jobs": args.jobs, "options": options.to_dict()},
                                 log=lambda line: output.write(line + "\n"))
            entry["result"] = result
            if expected_failure:
                if result.get("ok"):
                    raise AssertionError("The intentionally broken project unexpectedly succeeded.")
                reports = list((work / "outputs" / name).glob(".qt-build-*/.qt-diagnostics/QtPackageTool-report.json"))
                if not reports or json.loads(reports[0].read_text(encoding="utf-8"))["status"] != "failed":
                    raise AssertionError("The failed build did not retain its diagnostic report.")
            elif options.list_targets:
                if not result.get("ok") or not result.get("targets"):
                    raise AssertionError(f"Target inspection failed: {result}")
            else:
                if not result.get("ok"):
                    raise AssertionError(f"Build failed: {result}")
                package = Path(result["path"])
                reports = list(package.glob("QtPackageTool-report*.json"))
                if not reports:
                    raise AssertionError("The published package has no deployment report.")
                executables = [binary for binary in package.rglob("*.exe") if binary.name.casefold() not in ("qtwebengineprocess.exe", "qtwebengineprocessd.exe")]
                if not executables:
                    raise AssertionError("No application executable was published.")
                entry["startup"] = [launch(binary) for binary in executables]
                entry["report"] = str(reports[0])
                packages[name] = package
            entry["status"] = "passed"
        except Exception as exc:
            entry["error"] = str(exc)
        entry["seconds"] = round(time.monotonic() - started, 2)
        evidence["cases"].append(entry)
        save()
        print(f"{name}: {entry['status']}", flush=True)
        return entry

    if "core" in selected:
        for system in ("qmake", "cmake"):
            for configuration in ("Release", "Debug"):
                build(f"{system}-{configuration.lower()}", project[system], BuildOptions(configuration=configuration, smoke_test=True, smoke_timeout=5))
    if "multi" in selected:
        build("cmake-multi", project["multi"], BuildOptions(targets=("probe", "helper"), smoke_test=True, smoke_timeout=5))
    if "subdirs" in selected:
        build("qmake-subdirs", project["subdirs"], BuildOptions(targets=("first", "helper"), smoke_test=True, smoke_timeout=5))
    if "plugin" in selected:
        for configuration in ("Release", "Debug"):
            name = f"qmake-plugin-{configuration.lower()}"
            entry = build(name, project["plugin"], BuildOptions(configuration=configuration, targets=("plugin_host",), smoke_test=True, smoke_timeout=5))
            if entry["status"] == "passed" and not list((packages[name] / "plugins/widgets").glob("*.dll")):
                entry.update(status="failed", error="The evaluated plugin directory was not preserved.")
                save()
    if "preset_install" in selected:
        entry = build("preset-install", project["preset_install"], BuildOptions(preset="feature-release", install=True, smoke_test=True, smoke_timeout=5))
        if entry["status"] == "passed" and not (packages["preset-install"] / "share/config.txt").is_file():
            entry.update(status="failed", error="The CMake install tree lost its share/config.txt resource.")
            save()
    if "widgets" in selected:
        build("widgets", project["widgets"], BuildOptions(smoke_test=True, smoke_timeout=5))
    if "qml" in selected:
        build("quick-qml", project["qml"], BuildOptions(smoke_test=True, smoke_timeout=5))
    if "targets" in selected:
        build("cmake-targets", project["multi"], BuildOptions(list_targets=True))
        build("qmake-targets", project["subdirs"], BuildOptions(list_targets=True))
    if "failure" in selected:
        build("failure-retained", project["failure"], BuildOptions(keep_failed=True), expected_failure=True)
    if "deploy_zip" in selected:
        if "qmake-release" not in packages:
            build("qmake-release", project["qmake"], BuildOptions())
        if "qmake-release" in packages:
            entry = build("existing-exe-zip", packages["qmake-release"] / "probe.exe",
                          BuildOptions(mode="deploy", output_format="zip", package_name="FeatureProbe", smoke_test=True, smoke_timeout=5))
            if entry["status"] == "passed":
                archive_path = packages["existing-exe-zip"].parent / "FeatureProbe.zip"
                with zipfile.ZipFile(archive_path) as archive:
                    if archive.testzip() is not None or "probe.exe" not in archive.namelist():
                        entry.update(status="failed", error="The ZIP archive did not pass its CRC/content checks.")
                entry["archive"] = str(archive_path)
                save()
    if "inno" in selected:
        name = "inno-installer"
        entry = {"name": name, "status": "failed"}
        try:
            if "qmake-release" not in packages:
                build("qmake-release", project["qmake"], BuildOptions())
            iscc = args.iscc or next(ROOT.glob("logs/tools/inno*/ISCC.exe"), None)
            compiler = find_iscc(iscc)
            package = packages["qmake-release"]
            installer = create_artifact(package, format="inno", name="FeatureProbe", iscc=compiler)
            if installer.stat().st_size < 1024 or installer.read_bytes()[:2] != b"MZ":
                raise AssertionError("The Inno artifact is not a valid executable file.")
            entry.update(status="passed", path=str(installer), size=installer.stat().st_size,
                         scope="Installer generated only; install/uninstall is a separate acceptance.")
        except FileNotFoundError as exc:
            entry.update(status="skipped", reason=str(exc))
        except Exception as exc:
            entry["error"] = str(exc)
        evidence["cases"].append(entry)
        save()
    print(json.dumps({"ok": evidence["ok"], "complete": evidence["complete"], "result": str(work / "result.json")}, indent=2), flush=True)
    return 0 if evidence["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
