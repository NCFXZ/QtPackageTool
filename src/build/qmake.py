# SPDX-License-Identifier: GPL-3.0-or-later

"""qmake configuration arguments and evaluated Makefile metadata."""

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .options import BuildOptions
from .paths import deployment_path
from .qml import QML_SOURCE_COPY


# Record the evaluated build settings and stage out-of-tree destinations before
# the Makefile generator can create them.
QMAKE_SETTINGS = r"""qtpackage_build_settings = release
CONFIG(debug, debug|release): qtpackage_build_settings = debug
qtpackage_build_settings += $$QML_IMPORT_PATH
write_file($$OUT_PWD/.qt-settings-$$BUILD_PASS, qtpackage_build_settings)
!isEmpty(RESOURCES): write_file($$OUT_PWD/.qt-resources-$$BUILD_PASS, RESOURCES)
qtpackage_project_file = $$_PRO_FILE_
write_file($$OUT_PWD/.qt-project-$$BUILD_PASS, qtpackage_project_file)

!isEmpty(DESTDIR) {
    qtpackage_relative = $$relative_path($$DESTDIR, $$OUT_PWD)
    contains(qtpackage_relative, "^(\\.\\.(/.*)?|[A-Za-z]:.*|/.*)$") {
        !write_file($$OUT_PWD/.qt-destdir-$$BUILD_PASS, DESTDIR): error(Could not save DESTDIR)
        !isEmpty(QMAKE_POST_LINK) {
            qtpackage_absolute = $$absolute_path($$DESTDIR, $$OUT_PWD)
            qtpackage_boundary = "(?=$|[/\\\\\"])"
            qtpackage_link_command = $$join(QMAKE_POST_LINK, " ")
            qtpackage_paths = "(?:$$re_escape($$qtpackage_relative)|$$re_escape($$shell_path($$qtpackage_relative)))$${qtpackage_boundary}"
            qtpackage_link_command ~= "s>$${qtpackage_paths}>.qt-deployment>gi"
            qtpackage_paths = "(?:$$re_escape($$DESTDIR)|$$re_escape($$qtpackage_absolute)|$$re_escape($$shell_path($$qtpackage_absolute)))$${qtpackage_boundary}"
            qtpackage_link_command ~= "s>$${qtpackage_paths}>$$OUT_PWD/.qt-deployment>gi"
            QMAKE_POST_LINK = $$qtpackage_link_command
        }
        DESTDIR = .qt-deployment
    }
}"""

QMAKE_INTERMEDIATE_NAMES = {
    ".qt-intermediates",
    "makefile", "makefile.release", "makefile.debug", ".qmake.stash", ".qt-shadow.pri",
    ".qt-settings-", ".qt-settings-release", ".qt-settings-debug",
    ".qt-resources-", ".qt-resources-release", ".qt-resources-debug",
    ".qt-destdir-", ".qt-destdir-release", ".qt-destdir-debug",
    ".qt-project-", ".qt-project-release", ".qt-project-debug", ".qt-legacy-settings",
    ".qt-qml-check.qrc", ".qt-selected-qml", QML_SOURCE_COPY,
}


@dataclass(frozen=True)
class QMakeTarget:
    makefile: Path
    artifact: Path
    import_paths: list[str]
    resource_collections: list[str]
    publication_dir: Path
    name: str = ""
    project_file: Path | None = None
    kind: str = "executable"
    deployment_relative: Path | None = None


def is_qmake_intermediate(name: str) -> bool:
    """Whether a file in the qmake output folder is build input rather than package content."""
    name = name.casefold()
    # MinGW link scripts and the resource script generated for RC_ICONS or VERSION.
    return name in QMAKE_INTERMEDIATE_NAMES or name.startswith("object_script.") or name.endswith("_resource.rc")


def read_qmake_file(path: Path, *, for_make: bool = False) -> str:
    contents = path.read_bytes()
    try:
        text = contents.decode("utf-8")
    except UnicodeDecodeError:
        return contents.decode("mbcs")

    if for_make and not contents.isascii():
        # qmake writes UTF-8. MinGW make and nmake read paths using the ANSI code page.
        try:
            encoded = text.encode("mbcs")
        except UnicodeEncodeError as exc:
            raise ValueError(
                f"{path.name} contains characters that the Windows code page cannot represent."
            ) from exc
        if encoded != contents:
            path.write_bytes(encoded)
    return text


def configure_arguments(
    project: Path, build_root: Path, is_release: bool, options: BuildOptions | None = None,
    *, qt_major: int | None = None,
) -> list[str]:
    options = options or BuildOptions()
    extra = _validate_arguments(options.qmake_arguments)
    configuration = options.build_type(is_release)
    config_type = "debug" if configuration == "Debug" else "release"
    legacy = qt_major == 4
    if legacy:
        # Qt 4 qmake has no write_file/relative_path functions. Keep its build
        # products in the shadow tree using only legacy variable assignments.
        (build_root / ".qt-legacy-settings").write_text(config_type + "\n", encoding="ascii")
    else:
        (build_root / ".qt-shadow.pri").write_text(QMAKE_SETTINGS, encoding="ascii")
    qmake_input = str(project)
    if not qmake_input.isascii() and project.drive == build_root.drive:
        relative_input = os.path.relpath(project, build_root)
        if relative_input.isascii():
            qmake_input = relative_input
    args = [
        "-r",
        "-o",
        "Makefile",
        "CONFIG-=release",
        "CONFIG-=debug",
        f"CONFIG+={config_type}",
        *extra,
        qmake_input,
        "-after",
        "OBJECTS_DIR=.qt-intermediates/obj",
        "MOC_DIR=.qt-intermediates/moc",
        "RCC_DIR=.qt-intermediates/rcc",
        "UI_DIR=.qt-intermediates/ui",
    ]
    if configuration == "RelWithDebInfo":
        args.append("CONFIG+=force_debug_info")
    elif configuration == "MinSizeRel":
        args.append("CONFIG+=optimize_size")
    if legacy:
        args.extend(("CONFIG-=debug_and_release", "CONFIG-=release", "CONFIG-=debug", f"CONFIG+={config_type}", "DESTDIR=$$OUT_PWD/.qt-deployment"))
    else:
        # An absolute include also works in recursively evaluated SUBDIRS
        # projects; $$OUT_PWD changes for each subproject.
        include = (build_root / ".qt-shadow.pri").as_posix()
        args.append(f'include("{include}"):QTPACKAGE_SHADOW=1')
    return args


def _validate_arguments(arguments: tuple[str, ...]) -> list[str]:
    for value in arguments:
        if value.startswith(("-o", "-after", "-before", "-project", "-query", "-set", "-unset", "-install")):
            raise ValueError(f"qmake argument cannot change the packaging command or Makefile: {value}")
        if not value.startswith("-") and "=" not in value:
            raise ValueError(f"Unexpected qmake project path or argument: {value}")
        if value.partition("=")[0].rstrip("+-*") in ("DESTDIR", "OBJECTS_DIR", "MOC_DIR", "RCC_DIR", "UI_DIR"):
            raise ValueError(f"qmake argument cannot redirect the packaging output: {value}")
    return list(arguments)


def _read_target(
    root: Path, output_root: Path, is_release: bool, *, package_root: Path | None = None,
    allow_library: bool = False,
) -> QMakeTarget:
    package_root = package_root or root
    makefile = deployment_path(root, "Makefile")
    contents = read_qmake_file(makefile, for_make=True)
    target_pattern = r"(?m)^DESTDIR_TARGET[ \t]*=[ \t]*(.+)$"
    target = re.search(target_pattern, contents)
    mode = "release" if is_release else "debug"
    build_pass = ""
    if target is None and (root / f"Makefile.{mode.capitalize()}").is_file():
        build_pass = mode.capitalize()
        makefile = deployment_path(root, f"Makefile.{build_pass}")
        contents = read_qmake_file(makefile, for_make=True)
        target = re.search(target_pattern, contents)
    legacy_settings = deployment_path(package_root, ".qt-legacy-settings")
    legacy = legacy_settings.is_file()
    if target is None and legacy:
        target = re.search(r"(?m)^TARGET[ \t]*=[ \t]*(.+)$", contents)
    if not target:
        raise ValueError("qmake did not generate a single executable target.")
    settings_file = deployment_path(root, f".qt-settings-{build_pass}")
    if not settings_file.is_file() and not legacy:
        raise ValueError("qmake did not report the generated build settings.")
    settings = read_qmake_file(settings_file if settings_file.is_file() else legacy_settings).splitlines()
    actual_mode = settings[0].strip() if settings else ""
    if actual_mode != mode:
        raise ValueError(f"Project build mode {actual_mode!r} conflicts with requested {mode!r}.")
    import_paths = settings[1:]
    resources_file = deployment_path(root, f".qt-resources-{build_pass}")
    resource_collections = (
        read_qmake_file(resources_file).splitlines() if resources_file.is_file() else []
    )

    raw_target = target.group(1).strip().strip('"')
    variables = {name: value.strip() for name, value in re.findall(r"(?m)^([A-Za-z_][A-Za-z_0-9]*)[ \t]*=[ \t]*(.*)$", contents)}
    for _ in range(10):
        expanded = re.sub(r"\$\(([^)]+)\)|\$\{([^}]+)\}", lambda match: variables.get(match[1] or match[2], match[0]), raw_target)
        if expanded == raw_target:
            break
        raw_target = expanded
    if "$" in raw_target:
        raise ValueError(f"Unresolved qmake executable target: {raw_target}")
    relative = Path(raw_target.strip().strip('"'))
    if relative.is_absolute():
        normalized = Path(os.path.normpath(relative))
        if not normalized.is_relative_to(root):
            raise ValueError(f"Executable target is outside the output directory: {normalized}")
        relative = normalized.relative_to(root)
    suffix = relative.suffix.casefold()
    if relative.anchor or suffix not in ((".exe", ".dll") if allow_library else (".exe",)):
        raise ValueError(f"Invalid executable target in {makefile.name}: {relative}")
    deployment_path(root, relative.as_posix())

    metadata = deployment_path(root, f".qt-destdir-{build_pass}")
    publication = relative.parent
    if metadata.is_file():
        intended = Path(read_qmake_file(metadata).strip().strip('"'))
        intended = intended if intended.is_absolute() else root / intended
        normalized = Path(os.path.normpath(intended))
        if not normalized.is_relative_to(output_root):
            raise ValueError(f"Executable target is outside the output directory: {normalized}")
        publication = normalized.relative_to(output_root)
    if not publication.parts:
        publication = Path(mode)
    publication_dir = deployment_path(output_root, publication.as_posix())
    defines = re.search(r"(?m)^DEFINES[ \t]*=[ \t]*([^\r\n]*)", contents)
    plugin = suffix == ".dll" and defines and re.search(r"(?:^|\s)(?:-D|/D)QT_PLUGIN(?:\s|=|$)", defines[1])
    deployment_relative = None
    if plugin:
        destination = relative
        if metadata.is_file():
            # The original out-of-tree DESTDIR was redirected before qmake
            # generated the Makefile. Only a conventional plugins directory
            # proven to be inside this build can be preserved automatically.
            if not normalized.is_relative_to(package_root):
                raise ValueError("Cannot infer the deployment directory of a redirected qmake plugin outside this build. Use a relative plugin DESTDIR or an explicit external-file mapping for a separately built plugin.")
            original = normalized.relative_to(package_root)
            plugin_index = next((index for index, part in enumerate(original.parts) if part.casefold() == "plugins"), None)
            if plugin_index is None:
                raise ValueError("Cannot infer the deployment directory of a redirected qmake plugin. Use a relative DESTDIR such as plugins/widgets, or map a separately built plugin through external files.")
            destination = Path(*original.parts[plugin_index:]) / relative.name
        elif destination.parts and destination.parts[0].casefold() in ("release", "debug", ".qt-deployment"):
            destination = Path(*destination.parts[1:])
        deployment_path(package_root, destination.as_posix())
        deployment_relative = destination
    project_metadata = deployment_path(root, f".qt-project-{build_pass}")
    project_file = None
    if project_metadata.is_file():
        value = read_qmake_file(project_metadata).strip().strip('"')
        if value:
            project_file = Path(value)
    else:
        project = re.search(r"(?m)^#[ \t]*Project:[ \t]*(.+)$", contents)
        if project:
            project_file = Path(project[1].strip().strip('"'))
            if not project_file.is_absolute():
                project_file = (root / project_file).resolve()
    return QMakeTarget(makefile, relative, import_paths, resource_collections, publication_dir, relative.stem, project_file,
                       "executable" if suffix == ".exe" else "library", deployment_relative)


def read_artifacts(root: Path, output_root: Path, is_release: bool, options: BuildOptions | None = None) -> list[QMakeTarget]:
    """Read executable/DLL artifacts from recursively generated Makefiles.

    Only qmake's evaluated Makefiles and our per-project metadata are used;
    conditional SUBDIRS, .file/.subdir aliases and includes remain qmake's job.
    """
    options = options or BuildOptions()
    release = options.build_type(is_release) != "Debug"
    root = root.resolve()
    makefiles = sorted(root.rglob("Makefile"), key=lambda path: (len(path.parts), str(path).casefold()))
    artifacts = []
    for makefile in makefiles:
        deployment_path(root, makefile.relative_to(root).as_posix())
        contents = read_qmake_file(makefile)
        has_target = re.search(r"(?m)^(?:DESTDIR_TARGET|TARGET)[ \t]*=[ \t]*.+$", contents)
        if not has_target and not (makefile.parent / f"Makefile.{'Release' if release else 'Debug'}").is_file():
            continue
        # Static library and SUBDIRS templates do not produce deployable
        # artifacts. A malformed executable still raises its validation error.
        try:
            target = _read_target(makefile.parent, output_root, release, package_root=root, allow_library=True)
        except ValueError as exc:
            if str(exc).startswith("Invalid executable target") and re.search(r"\.(?:a|lib)(?:\"|$)", str(exc), re.IGNORECASE):
                continue
            raise
        relative = makefile.parent.relative_to(root) / target.artifact
        deployment_path(root, relative.as_posix())
        artifacts.append(QMakeTarget(
            deployment_path(root, "Makefile"), relative, target.import_paths, target.resource_collections,
            target.publication_dir if makefile.parent == root else deployment_path(output_root, "release" if release else "debug"),
            target.name, target.project_file, target.kind, target.deployment_relative,
        ))
    return artifacts


def read_targets(root: Path, output_root: Path, is_release: bool, options: BuildOptions | None = None) -> list[QMakeTarget]:
    """Return all executable targets, or the explicitly selected targets."""
    options = options or BuildOptions()
    targets = [target for target in read_artifacts(root, output_root, is_release, options) if target.kind == "executable"]
    # Names usually match TARGET. Resolve collisions with the build-relative
    # path, which remains stable for SUBDIRS aliases and duplicate app names.
    names = [target.name for target in targets]
    result = [QMakeTarget(
        target.makefile, target.artifact, target.import_paths, target.resource_collections, target.publication_dir,
        target.name if names.count(target.name) == 1 else target.artifact.with_suffix("").as_posix(), target.project_file,
    ) for target in targets]
    if options.targets and options.targets != ("*",):
        available = {target.name: target for target in result}
        missing = set(options.targets) - available.keys()
        if missing:
            raise ValueError(f"Unknown qmake executable targets: {', '.join(sorted(missing))}. Available: {', '.join(available)}")
        result = [available[name] for name in options.targets]
    if not result:
        raise ValueError("qmake did not generate an executable target.")
    return result


def read_target(root: Path, output_root: Path, is_release: bool, options: BuildOptions | None = None) -> QMakeTarget:
    """Compatibility entry point for a single application and SUBDIRS selection."""
    if options is None:
        try:
            return _read_target(root, output_root, is_release)
        except ValueError as exc:
            if str(exc) != "qmake did not generate a single executable target.":
                raise
    targets = read_targets(root, output_root, is_release, options)
    if len(targets) != 1:
        raise ValueError(f"The qmake project has several executables. Select the targets to package: {', '.join(target.name for target in targets)}")
    return targets[0]
