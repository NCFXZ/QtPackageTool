# SPDX-License-Identifier: GPL-3.0-or-later

"""Optional Authenticode signing of explicitly owned project copies."""

import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from build.paths import entry_status
from deployment.reports import sanitize_text
from deployment.tools import run_tool

# PFX passwords come only from the environment, never from saved settings.
PASSWORD_VARIABLE = "QTPACKAGETOOL_SIGN_PASSWORD"


def signing_enabled(options) -> bool:
    return bool(getattr(options, "sign_certificate", "") or getattr(options, "sign_thumbprint", ""))


def find_signtool(requested="") -> Path:
    candidates = [Path(requested)] if requested else []
    if not requested:
        if found := shutil.which("signtool.exe"):
            candidates.append(Path(found))
        kits = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Windows Kits" / "10" / "bin"
        if kits.is_dir():
            candidates.extend(sorted(kits.glob("*/x64/signtool.exe"), reverse=True))
    for path in candidates:
        entry_status(path.absolute())
        if path.is_file():
            return path.resolve(strict=True)
    raise FileNotFoundError("Windows SDK SignTool was not found. Select signtool.exe.")


def file_digest(path: Path, cancel_check=None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            if cancel_check:
                cancel_check()
            digest.update(block)
    return digest.hexdigest()


def write_checksum(path: Path, cancel_check=None) -> Path:
    text = f"{file_digest(path, cancel_check)}  {path.name}\n"
    for number in range(1, 10001):
        suffix = "" if number == 1 else f"-{number}"
        sidecar = path.with_name(path.name + f"{suffix}.sha256")
        try:
            stream = sidecar.open("x", encoding="utf-8", newline="\n")
            try:
                with stream:
                    stream.write(text)
            except BaseException:
                sidecar.unlink(missing_ok=True)
                raise
            return sidecar
        except FileExistsError:
            continue
    raise FileExistsError("Too many existing checksum files.")


def sign_file(path: Path, options, *, cancel_check=None) -> dict:
    """Sign a caller-selected staging file; never discover third-party targets."""
    path = Path(path).absolute()
    info = entry_status(path)
    if info is None or not path.is_file() or info.st_nlink > 1:
        raise ValueError("Only a regular, independently copied project file can be signed.")
    certificate = getattr(options, "sign_certificate", "")
    thumbprint = getattr(options, "sign_thumbprint", "").replace(" ", "")
    if bool(certificate) == bool(thumbprint):
        raise ValueError("Choose a signing certificate file or certificate thumbprint.")
    tool = find_signtool(getattr(options, "sign_tool", ""))
    arguments = ["sign", "/fd", "SHA256"]
    if certificate:
        source = Path(certificate).absolute()
        entry_status(source)
        if not source.is_file():
            raise FileNotFoundError("The signing certificate file was not found.")
        arguments.extend(("/f", str(source)))
        password = os.environ.get(PASSWORD_VARIABLE)
        if password:
            arguments.extend(("/p", password))
    else:
        if not re.fullmatch(r"[0-9a-fA-F]{40}", thumbprint):
            raise ValueError("The signing certificate thumbprint must contain 40 hexadecimal characters.")
        arguments.extend(("/sha1", thumbprint))
    timestamp = getattr(options, "sign_timestamp", "")
    if timestamp:
        parsed = urlsplit(timestamp)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("The timestamp server must be an HTTP or HTTPS URL without credentials.")
        arguments.extend(("/tr", timestamp, "/td", "SHA256"))
    arguments.append(str(path))
    result = run_tool(tool, arguments=arguments, timeout=getattr(options, "installer_timeout", 900), cancel_check=cancel_check)
    if result["status"] != "exited" or result["exit_code"] != 0:
        if result["status"] == "cancelled" and cancel_check:
            cancel_check()
        detail = sanitize_text(result.get("error") or result.get("output", "")).strip().splitlines()
        raise RuntimeError(f"Signing failed for {path.name}: {(detail[-1] if detail else result['status'])[:400]}")
    verified = run_tool(tool, arguments=("verify", "/pa", "/all", str(path)), timeout=120, cancel_check=cancel_check)
    if verified["status"] != "exited" or verified["exit_code"] != 0:
        if verified["status"] == "cancelled" and cancel_check:
            cancel_check()
        raise RuntimeError(f"Signature verification failed for {path.name}.")
    checksum = write_checksum(path, cancel_check)
    return {"file": str(path), "sha256": file_digest(path, cancel_check), "checksum": str(checksum), "verified": True,
            "timestamp_requested": bool(timestamp)}


def microsoft_binary_info(path: Path, *, cancel_check=None) -> dict:
    """Check the signed publisher and version metadata of user-provided runtimes."""
    path = Path(path).absolute()
    entry_status(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    # Some Windows PowerShell hosts pre-load ACL formatting metadata, which
    # otherwise prevents the Security module from loading a second copy. This
    # changes only this short-lived child session, never execution policy.
    script = ("$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
              "Remove-TypeData -TypeName System.Security.AccessControl.ObjectSecurity -ErrorAction SilentlyContinue;"
              "Import-Module Microsoft.PowerShell.Security -ErrorAction Stop;"
              "$p=$env:QTPACKAGETOOL_VERIFY_FILE;"
              "$s=Get-AuthenticodeSignature -LiteralPath $p;"
              "$v=[Diagnostics.FileVersionInfo]::GetVersionInfo($p);"
              "[pscustomobject]@{status=[string]$s.Status;subject=[string]$s.SignerCertificate.Subject;"
              "description=[string]$v.FileDescription;product=[string]$v.ProductName;version=[string]$v.ProductVersion}"
              "|ConvertTo-Json -Compress")
    environment = dict(os.environ, QTPACKAGETOOL_VERIFY_FILE=str(path))
    result = run_tool(powershell, arguments=("-NoProfile", "-NonInteractive", "-Command", script),
                      timeout=60, cancel_check=cancel_check, environment=environment)
    if result["status"] != "exited" or result["exit_code"] != 0:
        if result["status"] == "cancelled" and cancel_check:
            cancel_check()
        raise ValueError("The Microsoft runtime signature could not be checked.")
    try:
        metadata = json.loads(result["output"])
    except (ValueError, RecursionError) as exc:
        raise ValueError("The Microsoft runtime signature response is invalid.") from exc
    if (not isinstance(metadata, dict) or metadata.get("status") != "Valid"
        or not all(isinstance(metadata.get(field), str) for field in ("subject", "description", "product", "version"))
        or not re.search(r"(?:^|,\s*)O=Microsoft Corporation(?:,|$)", metadata.get("subject", ""), re.I)):
        raise ValueError("Select a runtime with a valid Microsoft Authenticode signature.")
    return metadata
