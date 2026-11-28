# SPDX-License-Identifier: GPL-3.0-or-later

"""Explicit Microsoft C++ runtime distribution without using developer System32."""

import json
import re
import shutil
from pathlib import Path

from build.paths import entry_status
from deployment.diagnostics import _files
from deployment.pe import read_pe_dependencies
from deployment.signing import file_digest, microsoft_binary_info


CRT = re.compile(r"(?:vcruntime|msvcp|msvcr|concrt|vcomp)(\d+)(?:_[\w]+)?d?\.dll", re.I)
ARCHES = {0x14C: "x86", 0x8664: "x64", 0xAA64: "arm64"}


def runtime_requirements(package: Path) -> tuple[set[str], set[str], set[int]]:
    names, architectures, versions = set(), set(), set()
    for path in _files(package):
        if path.suffix.casefold() not in (".exe", ".dll") or ".qt-runtime" in path.relative_to(package).parts:
            continue
        dependencies = read_pe_dependencies(path)
        for name in dependencies.imports:
            match = CRT.fullmatch(name)
            if match or name.casefold() == "ucrtbased.dll":
                if name.casefold().endswith("d.dll"):
                    raise ValueError("Debug Microsoft C++ runtimes cannot be redistributed.")
                if dependencies.machine not in ARCHES:
                    raise ValueError("The Microsoft runtime architecture is unsupported.")
                names.add(name.casefold())
                architectures.add(ARCHES[dependencies.machine])
                if match:
                    versions.add(int(match[1]) // 10)
    return names, architectures, versions


def _copy_new(source: Path, destination: Path, cancel_check):
    entry_status(source.absolute())
    if destination.exists():
        entry_status(destination)
        if destination.is_file() and file_digest(source, cancel_check) == file_digest(destination, cancel_check):
            return
        raise ValueError(f"A runtime file conflicts with the project: {destination.name}")
    created = False
    try:
        with source.open("rb") as origin:
            target = destination.open("xb")
            created = True
            with target:
                while block := origin.read(1024 * 1024):
                    if cancel_check:
                        cancel_check()
                    target.write(block)
        shutil.copystat(source, destination)
    except BaseException:
        if created:
            destination.unlink(missing_ok=True)
        raise


def prepare_runtime(package: Path, qt_bin: Path | None, compiler, options, configuration="Release", cancel_check=None) -> list[dict]:
    policy = getattr(options, "runtime_policy", "external")
    if policy == "external":
        return []
    package = Path(package).resolve(strict=True)
    names, architectures, versions = runtime_requirements(package)
    if not names:
        return [{"severity": "info", "code": "compiler-runtime", "message": "No Microsoft C++ runtime was required by the selected binaries."}]
    if len(architectures) != 1:
        raise ValueError("One runtime distribution policy requires a single target architecture.")
    architecture = next(iter(architectures))
    requested = getattr(options, "runtime_redist", "")
    if policy == "redist":
        if not requested:
            raise ValueError("Select the official Microsoft C++ Redistributable installer.")
        source = Path(requested).absolute()
        entry_status(source)
        source = source.resolve(strict=True)
        source_digest = file_digest(source, cancel_check)
        metadata = microsoft_binary_info(source, cancel_check=cancel_check)
        description = metadata.get("description", "") + " " + metadata.get("product", "")
        described = set(re.findall(r"\b(x86|x64|arm64)\b", description, re.I))
        match = re.match(r"(\d+)", metadata.get("version", ""))
        if architecture not in {item.casefold() for item in described} or not match or versions != {int(match[1])}:
            raise ValueError("The Microsoft Redistributable does not match the required architecture or runtime version.")
        directory = package / ".qt-runtime"
        if directory.exists():
            entry_status(directory)
        directory.mkdir(exist_ok=True)
        destination = directory / f"vc_redist.{architecture}.exe"
        _copy_new(source, destination, cancel_check)
        if file_digest(destination, cancel_check) != source_digest:
            raise ValueError("The Microsoft Redistributable changed while it was being copied.")
        copied_metadata = microsoft_binary_info(destination, cancel_check=cancel_check)
        if any(copied_metadata.get(key) != metadata.get(key) for key in ("version", "description", "product")):
            raise ValueError("The copied Microsoft Redistributable metadata changed.")
        manifest = directory / "redistributable.json"
        payload = {"file": destination.name, "sha256": file_digest(destination, cancel_check),
                   "architecture": architecture, "version": metadata.get("version"), "publisher": "Microsoft Corporation"}
        if manifest.exists():
            if installer_redist(package) != destination:
                raise ValueError("The bundled runtime manifest conflicts with the selected runtime.")
        else:
            with manifest.open("x", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
        return [{"severity": "info", "code": "compiler-runtime-redist", "source": str(source),
                 "destination": destination.relative_to(package).as_posix(),
                 "message": "The official Microsoft Redistributable is included; the generated installer can install it on the target machine."}]
    if policy != "app-local":
        raise ValueError(f"Unsupported Microsoft runtime policy: {policy}")
    if any(version < 10 for version in versions):
        raise ValueError("Visual C++ 2005/2008 side-by-side runtimes require the official Redistributable policy.")
    candidates = []
    if requested:
        candidates.append(Path(requested))
    if compiler is not None:
        directory = Path(compiler.directory)
        for parent in (directory, *directory.parents):
            for root in (parent / "Redist" / "MSVC", parent / "redist"):
                if root.is_dir():
                    candidates.extend(root.glob(f"*/{architecture}/Microsoft.VC*.CRT"))
                    candidates.extend(root.glob(f"{architecture}/Microsoft.VC*.CRT"))
    selected = None
    for candidate in sorted(set(candidates), key=lambda path: str(path).casefold(), reverse=True):
        entry_status(candidate.absolute())
        if candidate.is_dir() and all((candidate / name).is_file() for name in names):
            selected = candidate
            break
    if selected is None:
        raise FileNotFoundError("The matching Visual Studio Redist CRT folder was not found. Select its Microsoft.VC*.CRT folder.")
    diagnostics, pending, visited = [], list(names), set()
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        source = selected / name
        if not source.is_file():
            raise FileNotFoundError(f"A required runtime was not found in the selected Redist folder: {name}")
        if cancel_check:
            cancel_check()
        source_digest = file_digest(source, cancel_check)
        metadata = microsoft_binary_info(source, cancel_check=cancel_check)
        expected_version = int(CRT.fullmatch(name)[1]) // 10
        version = re.match(r"(\d+)", metadata.get("version", ""))
        if not version or int(version[1]) != expected_version:
            raise ValueError(f"The Microsoft runtime version does not match its required DLL name: {name}")
        dependencies = read_pe_dependencies(source)
        if ARCHES.get(dependencies.machine) != architecture:
            raise ValueError(f"The Microsoft runtime has the wrong architecture: {name}")
        for dependency in dependencies.imports:
            if CRT.fullmatch(dependency):
                if dependency.casefold().endswith("d.dll"):
                    raise ValueError("Debug Microsoft C++ runtimes cannot be redistributed.")
                pending.append(dependency.casefold())
        destination = package / name
        _copy_new(source, destination, cancel_check)
        if file_digest(destination, cancel_check) != source_digest:
            raise ValueError(f"The Microsoft runtime changed while it was being copied: {name}")
        microsoft_binary_info(destination, cancel_check=cancel_check)
        if read_pe_dependencies(destination).machine != dependencies.machine:
            raise ValueError(f"The copied Microsoft runtime has the wrong architecture: {name}")
        diagnostics.append({"severity": "info", "code": "compiler-runtime-app-local", "source": str(source),
                            "destination": name, "message": f"Collected {name} from the verified Microsoft Redist folder."})
    return diagnostics


def installer_redist(package: Path) -> Path | None:
    manifests = [path for path in _files(package) if path.name == "redistributable.json" and path.parent.name == ".qt-runtime"]
    if not manifests:
        return None
    if len(manifests) != 1:
        raise ValueError("The package contains multiple Microsoft runtime installer manifests.")
    manifest = manifests[0]
    entry_status(manifest)
    if manifest.stat().st_size > 4096:
        raise ValueError("The bundled runtime manifest is invalid.")
    try:
        metadata = json.loads(manifest.read_text(encoding="utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ValueError("The bundled runtime manifest is invalid.") from exc
    name = metadata.get("file") if isinstance(metadata, dict) else None
    if not isinstance(name, str) or Path(name).name != name or not re.fullmatch(r"vc_redist\.(?:x86|x64|arm64)\.exe", name):
        raise ValueError("The bundled runtime filename is invalid.")
    executable = manifest.parent / name
    entry_status(executable)
    if file_digest(executable) != metadata.get("sha256"):
        raise ValueError("The bundled Microsoft runtime checksum does not match.")
    return executable
