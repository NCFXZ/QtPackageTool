# SPDX-License-Identifier: GPL-3.0-or-later

"""Create portable archives and per-user Inno installers for deployed projects."""

import os
import fnmatch
import re
import shutil
import tempfile
import uuid
import zipfile
from pathlib import Path

from build.paths import entry_status
from deployment.diagnostics import _files


def _output(parent: Path, stem: str, suffix: str):
    for number in range(1, 100001):
        candidate = parent / f"{stem}{'' if number == 1 else '-' + str(number)}{suffix}"
        try:
            return candidate, candidate.open("xb")
        except FileExistsError:
            continue
    raise FileExistsError("Too many existing package output names.")


def _name(text: str) -> str:
    if not text or text in (".", "..") or text.endswith((".", " ")) or re.search(r'[<>:"/\\|?*\x00-\x1f]', text) or Path(text).is_reserved():
        raise ValueError("Package name must be a valid single Windows filename.")
    return text


def find_iscc(requested: Path | None = None) -> Path:
    candidates = [Path(requested)] if requested else []
    if requested is None:
        if executable := shutil.which("ISCC.exe"):
            candidates.append(Path(executable))
        for parent in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if parent:
                candidates.extend(Path(parent) / f"Inno Setup {version}" / "ISCC.exe" for version in (7, 6))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError("Inno Setup compiler was not found. Install Inno Setup 6/7 or specify ISCC.exe.")


def installer_script(package: Path, output: Path, name: str, version: str, *, options=None) -> str:
    name = _name(name)
    if not re.fullmatch(r"\d+(?:\.\d+){0,3}", version):
        raise ValueError("Installer version must have one to four numeric components.")
    def quote(value):
        value = str(value)
        if any(ord(char) < 32 for char in value):
            raise ValueError("Installer values cannot contain control characters.")
        return value.replace("{", "{{").replace('"', '""')
    app_id = (uuid.UUID(options.installer_app_id) if getattr(options, "installer_app_id", "")
              else uuid.uuid5(uuid.NAMESPACE_URL, "QtPackageTool/project/" + name.casefold()))
    script = (f"[Setup]\nAppId={{{{{app_id}}}\nAppName={quote(name)}\nAppVersion={version}\n"
              f"DefaultDirName={{localappdata}}\\Programs\\{quote(name)}\nPrivilegesRequired=lowest\n"
              f"OutputDir={quote(output)}\nOutputBaseFilename=setup\nCompression=lzma2\nSolidCompression=yes\n"
              "DisableProgramGroupPage=yes\nWizardStyle=modern\nCloseApplications=yes\nRestartApplications=no\n")
    if getattr(options, "publisher", ""):
        script += f"AppPublisher={quote(options.publisher)}\n"
    for field, directive in (("installer_icon", "SetupIconFile"), ("license_file", "LicenseFile")):
        if value := getattr(options, field, ""):
            path = Path(value).absolute()
            entry_status(path)
            if not path.is_file():
                raise FileNotFoundError(f"Installer {field} was not found: {path}")
            script += f"{directive}={quote(path)}\n"
    languages = getattr(options, "installer_languages", ("english",))
    if not languages:
        raise ValueError("Choose at least one installer language.")
    script += "\n[Languages]\n"
    language_names = {"chinesesimp": "ChineseSimplified", "chinesetrad": "ChineseTraditional"}
    for language in dict.fromkeys(language.casefold() for language in languages):
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]*", language):
            raise ValueError("Installer languages must be Inno language names.")
        source = "compiler:Default.isl" if language.casefold() == "english" else f"compiler:Languages\\{language_names.get(language.casefold(), language)}.isl"
        script += f'Name: "{language.casefold()}"; MessagesFile: "{source}"\n'
    script += ("\n[Files]\n"
              f'Source: "{quote(package)}\\*"; DestDir: "{{app}}"; Flags: ignoreversion recursesubdirs createallsubdirs\n')
    executables = sorted((path for path in _files(package) if path.suffix.casefold() == ".exe"
                          and path.name.casefold() not in ("qtwebengineprocess.exe", "qtwebengineprocessd.exe")
                          and not re.fullmatch(r"unins\d*\.exe", path.name, re.I)),
                         key=lambda path: (path.stem.casefold() != name.casefold(), len(path.relative_to(package).parts), path.name.casefold()))
    if executables:
        relative = executables[0].relative_to(package)
        filename = "{app}\\" + quote(str(relative))
        directory = "{app}" if relative.parent == Path(".") else "{app}\\" + quote(str(relative.parent))
        script += f'\n[Icons]\nName: "{{autoprograms}}\\{quote(name)}"; Filename: "{filename}"; WorkingDir: "{directory}"\n'
        if getattr(options, "desktop_shortcut", False):
            script += f'Name: "{{autodesktop}}\\{quote(name)}"; Filename: "{filename}"; WorkingDir: "{directory}"\n'
    if getattr(options, "runtime_policy", "external") == "redist":
        from deployment.runtimes import installer_redist
        runtime = installer_redist(package)
        if runtime is None:
            from deployment.runtimes import runtime_requirements
            if runtime_requirements(package)[0]:
                raise ValueError("Prepare the official Microsoft Redistributable before creating its installer.")
            return script
        runtime_executable = "{app}\\" + quote(str(runtime.relative_to(package)))
        script += (f'\n[Run]\nFilename: "{runtime_executable}"; Parameters: "/install /quiet /norestart"; '
                   'Verb: "runas"; Flags: shellexec waituntilterminated\n')
    return script


def _preparation_files(package: Path, native: bool, cancel_check):
    if not native:
        return _files(package, cancel_check)
    files = []
    for parent, directories, names in os.walk(package, followlinks=False):
        if cancel_check:
            cancel_check()
        links = [name for name in directories if (Path(parent) / name).is_symlink()]
        for name in names + links:
            path = Path(parent) / name
            if path.is_symlink() and not path.resolve(strict=True).is_relative_to(package):
                raise ValueError(f"A platform package link points outside the package: {path}")
            files.append(path)
            if len(files) > 100000:
                raise ValueError("The package contains too many files.")
    return files


def prepare_package(package: Path, options, *, protected_files=(), project_files=(), cancel_check=None) -> dict:
    """Apply opt-in changes only to the caller's isolated staging directory."""
    from deployment.signing import signing_enabled, sign_file
    package = Path(package).resolve(strict=True)
    native = getattr(options, "backend", "windows") != "windows"
    files = _preparation_files(package, native, cancel_check)
    protected = {Path(path).resolve(strict=True) for path in protected_files}
    if any(not path.is_relative_to(package) for path in protected):
        raise ValueError("Protected runtime files must be inside the package.")
    patterns = tuple(getattr(options, "exclude_patterns", ()))
    for pattern in patterns:
        normalized = pattern.replace("\\", "/")
        if (not normalized or Path(normalized).is_absolute() or ":" in normalized
            or ".." in normalized.split("/") or any(ord(char) < 32 for char in normalized)):
            raise ValueError("Package exclusion patterns must be relative paths without parent traversal.")
    excluded = [path for path in files if any(fnmatch.fnmatchcase(path.relative_to(package).as_posix().casefold(),
                                                                pattern.replace("\\", "/").casefold())
                                             or ("/" not in pattern.replace("\\", "/") and fnmatch.fnmatchcase(path.name.casefold(), pattern.casefold()))
                                             for pattern in patterns)]
    runtime_suffixes = {".exe", ".dll", ".qml", ".js", ".mjs", ".rcc", ".pak"}
    for path in excluded:
        if (path.resolve() in protected or path.is_symlink() or ".qt-runtime" in {part.casefold() for part in path.relative_to(package).parts}
            or path.suffix.casefold() in runtime_suffixes
            or path.name.casefold() in ("qt.conf", "qt6.conf", "qmldir")
            or native and (".so" in path.name or path.suffix.casefold() in (".dylib", ".wasm", ".apk", ".aab")
                           or any(part.endswith(".framework") for part in path.parts))):
            raise ValueError(f"An exclusion matches a required or runtime-sensitive file: {path.relative_to(package)}")
    symbols = None
    symbol_files = [path for path in files if not path.is_symlink() and path.suffix.casefold() == ".pdb"] if getattr(options, "archive_symbols", False) else []
    if symbol_files:
        with tempfile.TemporaryDirectory(prefix=".qt-symbols-", dir=package.parent) as temporary:
            work = Path(temporary)
            staging = work / "symbols"
            staging.mkdir()
            for path in symbol_files:
                if cancel_check:
                    cancel_check()
                destination = staging / path.relative_to(package)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, destination)
            archive = create_artifact(staging, name=(getattr(options, "package_name", "") or package.name.strip(".") or "project") + "-symbols",
                                      cancel_check=cancel_check)
            symbols, target = _output(package.parent, archive.stem, ".zip")
            try:
                with archive.open("rb") as source, target:
                    while block := source.read(1024 * 1024):
                        if cancel_check:
                            cancel_check()
                        target.write(block)
            except BaseException:
                symbols.unlink(missing_ok=True)
                raise
        for path in symbol_files:
            path.unlink()
        from deployment.signing import write_checksum
        write_checksum(symbols, cancel_check)
    for path in excluded:
        if cancel_check:
            cancel_check()
        path.unlink(missing_ok=True)
    signed = []
    if signing_enabled(options):
        for path in dict.fromkeys(Path(path).absolute() for path in project_files):
            if not path.resolve(strict=True).is_relative_to(package):
                raise ValueError("Signing targets must be project copies inside the package.")
            if path.suffix.casefold() not in (".exe", ".dll"):
                raise ValueError("Project signing targets must be EXE or DLL files.")
            result = sign_file(path, options, cancel_check=cancel_check)
            signed.append({**result, "file": path.relative_to(package).as_posix(),
                           "checksum": Path(result["checksum"]).relative_to(package).as_posix()})
    return {"excluded": [path.relative_to(package).as_posix() for path in excluded], "symbols": symbols,
            "signed": signed, "diagnostics": []}


def create_artifact(package: Path, *, format: str = "zip", name: str = "", version: str = "1.0.0",
                    iscc: Path | None = None, cancel_check=None, options=None, log=None) -> Path:
    entry_status(package.absolute())
    package = package.resolve(strict=True)
    if not package.is_dir():
        raise NotADirectoryError(package)
    if format == "folder":
        return package
    if format not in ("zip", "inno"):
        raise ValueError(f"Unsupported package format: {format}")
    stem = _name(name or package.name)
    files = _files(package, cancel_check)
    if format == "inno" and not name:
        executables = [path for path in files if path.suffix.casefold() == ".exe"
                       and path.name.casefold() not in ("qtwebengineprocess.exe", "qtwebengineprocessd.exe")
                       and not re.fullmatch(r"unins\d*\.exe", path.name, re.I)]
        if len(executables) == 1:
            stem = _name(executables[0].stem)
    if cancel_check:
        cancel_check()
    if format == "zip":
        output, stream = _output(package.parent, stem, ".zip")
        try:
            with stream, zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                for directory, children, names in os.walk(package, followlinks=False):
                    if cancel_check:
                        cancel_check()
                    if not children and not names and Path(directory) != package:
                        archive.writestr(Path(directory).relative_to(package).as_posix() + "/", b"")
                for path in files:
                    if cancel_check:
                        cancel_check()
                    entry_status(path)
                    info = zipfile.ZipInfo.from_file(path, arcname=path.relative_to(package).as_posix(), strict_timestamps=False)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    with path.open("rb") as source, archive.open(info, "w", force_zip64=True) as target:
                        while block := source.read(1024 * 1024):
                            if cancel_check:
                                cancel_check()
                            target.write(block)
        except BaseException:
            output.unlink(missing_ok=True)
            raise
        from deployment.signing import write_checksum
        try:
            write_checksum(output, cancel_check)
        except BaseException:
            output.unlink(missing_ok=True)
            raise
        return output
    compiler = find_iscc(iscc)
    from deployment.tools import run_tool

    with tempfile.TemporaryDirectory(prefix=".qt-installer-", dir=package.parent) as temporary:
        work = Path(temporary)
        script = work / "project.iss"
        script.write_text(installer_script(package, work, stem, version, options=options), encoding="utf-8-sig", newline="\n")
        result = run_tool(compiler, arguments=(str(script),), timeout=getattr(options, "installer_timeout", 900), cancel_check=cancel_check,
                          output_callback=(lambda text, stderr: log(text)) if log else None)
        if result["status"] != "exited" or result["exit_code"] != 0:
            if result["status"] == "cancelled" and cancel_check:
                cancel_check()
            detail = result.get("error") or next((line for line in result["output"].splitlines()
                                                  if re.search(r"error(?: on line|:)|fatal", line, re.I)), "")
            if not detail:
                detail = next((line for line in reversed(result["output"].splitlines()) if line.strip()), f"exit code {result['exit_code']}")
            raise RuntimeError(f"Inno Setup could not create the installer ({result['status']}): {detail[:1000]}")
        built = work / "setup.exe"
        if not built.is_file():
            raise FileNotFoundError("Inno Setup did not produce setup.exe.")
        output, stream = _output(package.parent, stem + "-Setup", ".exe")
        try:
            with stream, built.open("rb") as source:
                while block := source.read(1024 * 1024):
                    if cancel_check:
                        cancel_check()
                    stream.write(block)
        except BaseException:
            output.unlink(missing_ok=True)
            raise
    from deployment.signing import sign_file, signing_enabled, write_checksum
    try:
        if signing_enabled(options):
            sign_file(output, options, cancel_check=cancel_check)
        else:
            write_checksum(output, cancel_check)
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    return output


def artifact_from_folder(package: Path, *, options, project_files=(), cancel_check=None, log=None) -> dict:
    """Package an existing folder without editing any of its original files."""
    from deployment.runtimes import prepare_runtime
    from deployment.signing import signing_enabled, write_checksum
    package = Path(package).absolute()
    entry_status(package)
    package = package.resolve(strict=True)
    if not package.is_dir():
        raise NotADirectoryError(package)
    targets = []
    for value in project_files:
        relative = Path(value)
        if relative.is_absolute() or relative.anchor or ".." in relative.parts:
            raise ValueError("Artifact signing targets must be relative paths inside the selected folder.")
        source = package / relative
        entry_status(source)
        if not source.is_file() or not source.resolve(strict=True).is_relative_to(package):
            raise ValueError("An artifact signing target was not found inside the selected folder.")
        targets.append(relative)
    if signing_enabled(options) and options.output_format == "zip" and not targets:
        raise ValueError("Select --sign-target for the owned project EXE/DLL files in a ZIP.")
    modified = bool(options.exclude_patterns or options.archive_symbols or options.runtime_policy != "external" or targets)
    if not modified:
        result = create_artifact(package, format=options.output_format, name=options.package_name,
                                 version=options.package_version, cancel_check=cancel_check, options=options, log=log)
        return {"path": str(result)}
    files = _files(package, cancel_check)
    with tempfile.TemporaryDirectory(prefix=".qt-artifact-", dir=package.parent) as temporary:
        work = Path(temporary)
        staged = work / package.name
        staged.mkdir()
        for directory, children, names in os.walk(package, followlinks=False):
            if cancel_check:
                cancel_check()
            (staged / Path(directory).relative_to(package)).mkdir(parents=True, exist_ok=True)
        for source in files:
            destination = staged / source.relative_to(package)
            with source.open("rb") as origin, destination.open("xb") as target:
                while block := origin.read(1024 * 1024):
                    if cancel_check:
                        cancel_check()
                    target.write(block)
            shutil.copystat(source, destination)
        diagnostics = prepare_runtime(staged, None, None, options, cancel_check=cancel_check)
        preparation = prepare_package(staged, options, project_files=[staged / target for target in targets], cancel_check=cancel_check)
        result = create_artifact(staged, format=options.output_format, name=options.package_name,
                                 version=options.package_version, options=options, cancel_check=cancel_check, log=log)
        outputs = []
        def publish(source):
            destination, stream = _output(package.parent, source.stem, source.suffix)
            outputs.append(destination)
            with source.open("rb") as origin, stream:
                while block := origin.read(1024 * 1024):
                    if cancel_check:
                        cancel_check()
                    stream.write(block)
            outputs.append(write_checksum(destination, cancel_check))
            return destination
        try:
            published = publish(result)
            symbols = publish(preparation["symbols"]) if preparation["symbols"] else None
        except BaseException:
            for path in outputs:
                path.unlink(missing_ok=True)
            raise
        return {"path": str(published), "symbols": str(symbols) if symbols else None,
                "excluded": preparation["excluded"], "signed": preparation["signed"], "diagnostics": diagnostics}
