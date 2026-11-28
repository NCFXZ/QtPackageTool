# SPDX-License-Identifier: GPL-3.0-or-later

"""Deployment of historical Qt 4 and statically linked desktop applications."""

import hashlib
import re
import shutil
from pathlib import Path

from build.paths import entry_status
from deployment.diagnostics import _files, resolve_third_party
from deployment.pe import read_pe_dependencies
from deployment.qt_config import read_qt_paths


def _copy(source: Path, target: Path, check_cancelled, root: Path) -> None:
    check_cancelled()
    entry_status(source)
    current = root
    for part in target.relative_to(root).parts:
        current /= part
        entry_status(current)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        def digest(path):
            value = hashlib.sha256()
            with path.open("rb") as stream:
                while block := stream.read(1024 * 1024):
                    check_cancelled()
                    value.update(block)
            return value.digest()
        if digest(source) != digest(target):
            raise ValueError(f"Conflicting Qt 4 deployment file: {target}")
        return
    stream = target.open("xb")
    try:
        with stream, source.open("rb") as origin:
            while block := origin.read(1024 * 1024):
                check_cancelled()
                stream.write(block)
        shutil.copystat(source, target)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def _compatible(path: Path, machine: int | None, debug: bool) -> bool:
    dependencies = read_pe_dependencies(path)
    if machine and dependencies.machine != machine:
        return False
    modes = [bool(match[2]) for name in dependencies.imports
             if (match := re.fullmatch(r"Qt([A-Za-z0-9_]+?)(d?)4\.dll", name, re.I))]
    return not modes or all(mode == debug for mode in modes)


def _paths(package: Path) -> tuple[Path, Path]:
    config = package / "qt.conf"
    entry_status(config)
    paths = read_qt_paths(package, 4)
    prefix = Path(paths.get("prefix", "."))
    def local(key, default):
        raw = Path(paths.get(key, default))
        if prefix.is_absolute() or raw.is_absolute():
            raise ValueError(f"Qt 4 runtime path must be relative to the package: {key}")
        target = package / prefix / raw
        if not target.resolve().is_relative_to(package):
            raise ValueError(f"Qt 4 runtime path points outside the package: {key}")
        current = package
        for part in target.relative_to(package).parts:
            current /= part
            entry_status(current)
        return target
    return local("plugins", "."), local("imports", "imports")


def deploy_legacy(package: Path, qt_bin: Path, *, static: bool = False,
                  configuration: str = "Release", check_cancelled=lambda: None) -> list[dict]:
    entry_status(package.absolute())
    package = package.resolve(strict=True)
    qt_bin = qt_bin.absolute()
    check_cancelled()
    def collect_dependencies():
        # External files and explicit third-party directories are applied after
        # this Qt staging phase. Only final validation may report them missing.
        return [item for item in resolve_third_party(package, (), qt_bin=qt_bin, cancel_check=check_cancelled)
                if item.get("code") != "missing-dll"]
    if static:
        for binary in _files(package, check_cancelled):
            if binary.suffix.casefold() not in (".exe", ".dll"):
                continue
            dependencies = read_pe_dependencies(binary)
            if any(re.fullmatch(r"Qt[56][A-Za-z0-9_]+\.dll|Qt[A-Za-z0-9_]+4\.dll", name, re.I)
                   for name in (*dependencies.imports, *dependencies.delay_imports)):
                raise ValueError(f"A static Qt kit was selected, but {binary.name} imports a shared Qt runtime.")
        diagnostics = collect_dependencies()
        return [*diagnostics, {"severity": "warning", "code": "static-plugins",
                 "message": "Static Qt plugins must already be linked by the project, using Qt's static plugin import helpers or Q_IMPORT_PLUGIN. Packaging cannot add an unlinked platform, image, SQL, or QML plugin; application-specific runtime testing is still required."}]
    diagnostics = collect_dependencies()
    runtime = {path.name.casefold() for path in package.glob("*.dll")}
    groups = ["codecs"]
    if any(name.startswith("qtgui") for name in runtime):
        groups.extend(("imageformats", "iconengines", "accessible", "graphicssystems"))
    if any(name.startswith("qtsql") for name in runtime):
        groups.append("sqldrivers")
    if any(name.startswith("qtnetwork") for name in runtime):
        groups.append("bearer")
    if any(name.startswith("phonon") for name in runtime):
        groups.append("phonon_backend")
    binaries = list(package.glob("*.exe"))
    machine = read_pe_dependencies(binaries[0]).machine if binaries else None
    debug = configuration == "Debug"
    plugins_root, imports_root = _paths(package)
    for group in groups:
        source_group = qt_bin.parent / "plugins" / group
        entry_status(source_group)
        for source in source_group.glob("*.dll"):
            check_cancelled()
            if not _compatible(source, machine, debug):
                continue
            target = plugins_root / group / source.name
            _copy(source, target, check_cancelled, package)
            diagnostics.append({"severity": "info", "code": "qt4-plugin", "source": str(source),
                                "destination": target.relative_to(package).as_posix(), "message": f"Collected Qt 4 plugin: {source.name}"})
    if any(name.startswith("qtdeclarative") for name in runtime):
        imports = qt_bin.parent / "imports"
        if imports.is_dir():
            for source in _files(imports, check_cancelled):
                check_cancelled()
                if source.suffix.casefold() == ".dll" and not _compatible(source, machine, debug):
                    continue
                target = imports_root / source.relative_to(imports)
                _copy(source, target, check_cancelled, package)
                diagnostics.append({"severity": "info", "code": "qt4-qml", "source": str(source),
                                    "destination": target.relative_to(package).as_posix(), "message": f"Collected Qt 4 QML import: {source.relative_to(imports)}"})
    # Plugins can introduce further native DLL dependencies. Resolve again only
    # after the selected plugin and import set has been staged.
    plugin_diagnostics = collect_dependencies()
    diagnostics.extend(plugin_diagnostics)
    config = package / "qt.conf"
    if not config.exists():
        with config.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write("[Paths]\nPrefix=.\nPlugins=.\nImports=imports\n")
    diagnostics.append({"severity": "warning", "code": "qt4-validation",
                        "message": "Qt 4 runtime files and matching plugins were collected. QML 1 and application-specific dynamically loaded modules require runtime acceptance; Qt 5/6 qmlimportscanner validation is not applied to Qt 4."})
    return diagnostics
