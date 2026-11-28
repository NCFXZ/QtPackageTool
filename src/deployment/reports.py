# SPDX-License-Identifier: GPL-3.0-or-later

"""Portable deployment manifests and human-readable reports for user projects."""

import hashlib
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

from deployment.diagnostics import _files


_SECRET_NAME = re.compile(r"password|passwd|secret|token|credential|authorization|api[_-]?key", re.I)
_REDACTED = "[redacted]"


def _secret_option(value: str) -> bool:
    """Recognize option names, including CMake cache types and signing passwords."""
    return value.casefold() == "/p" or bool(_SECRET_NAME.search(value))


def _sanitize_queries(value: str) -> str:
    # Match prefixes independently so a public redirect parameter cannot hide
    # a secret key in its nested URL. Covered values are skipped, keeping a
    # long chain of nested secret parameters linear rather than rescanning it.
    pieces, cursor = [], 0
    boundary = re.compile(r"\s+(?:--?[A-Za-z]|/p(?:\s|$))|[&#\r\n]|$", re.I)
    for match in re.finditer(r"[?&]([^=?&#\s]+)=", value):
        if match.start() < cursor or not _SECRET_NAME.search(unquote(match[1])):
            continue
        end = boundary.search(value, match.end()).start()
        pieces.extend((value[cursor:match.end()], _REDACTED))
        cursor = end
    return "".join(pieces) + value[cursor:]


def sanitize_text(value: str) -> str:
    """Filter rendered diagnostics; unquoted secret values are hidden to the next option or line end.

    Text has lost argv boundaries, so favor hiding too much over retaining part
    of a multi-word credential. Structured argument lists use those boundaries.
    """
    value = str(value)
    value = re.sub(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]*://)[^/\s?#@]+@", r"\1[redacted]@", value)
    # Query keys use the same secret vocabulary as structured metadata. Decode
    # the key for classification while preserving the original URL spelling.
    value = _sanitize_queries(value)
    name = r"(?:[\w.-]*(?:password|passwd|secret|token|credential|authorization|api[_-]?key)[\w.-]*)(?::[\w]+)?"
    prefix = rf"(?:(?<![\w?&.-])(?:--?D?|/)?{name}\s*(?:=|:)\s*|(?<!\S)(?:--?{name}|/p)\s+)"
    return re.sub(rf'''(?i)({prefix})(?!\s*\[redacted\])(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\r\n]*?)(?=\s+(?:--?[A-Za-z]|/p(?:\s|$))|[\r\n]|$)''',
                  lambda match: match[1] + _REDACTED, value)


def _redact(value):
    if isinstance(value, dict):
        return {str(key): _REDACTED if _SECRET_NAME.search(str(key))
                else _redact(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        result, hide_next = [], False
        for item in value:
            if hide_next:
                result.append(_REDACTED)
                hide_next = False
                continue
            if isinstance(item, str):
                key, separator, _ = item.partition("=")
                if separator and _secret_option(key) and (item.startswith(("-", "/")) or not any(char.isspace() for char in key)):
                    result.append(key + "=" + _REDACTED)
                    continue
                if not separator and item.startswith(("-", "/")) and _secret_option(item) and not any(char.isspace() for char in item):
                    result.append(item)
                    hide_next = True
                    continue
            result.append(_redact(item))
        return result
    if isinstance(value, Path):
        return sanitize_text(str(value))
    if isinstance(value, str):
        return sanitize_text(value)
    return value


def redact_metadata(value):
    """Apply the deployment report's secret filtering to CLI/batch metadata."""
    return _redact(value)


def write_report(package: Path, metadata: dict, *, diagnostics=(), status: str = "success", cancel_check=None) -> Path:
    """Write a new JSON and HTML report without overwriting project-supplied files."""
    package = package.resolve(strict=True)
    issues = list(diagnostics)
    sources = dict(metadata.get("sources", {}))
    for issue in issues:
        if isinstance(issue, dict) and issue.get("source") and issue.get("destination"):
            sources[issue["destination"]] = issue["source"]
    entries = []
    for path in _files(package, cancel_check):
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                if cancel_check:
                    cancel_check()
                digest.update(block)
        relative = path.relative_to(package).as_posix()
        entries.append({"path": relative, "size": path.stat().st_size, "sha256": digest.hexdigest(),
                        "source": _redact(sources.get(relative, "unrecorded"))})
    payload = {"schema": 1, "created_utc": datetime.now(timezone.utc).isoformat(), "status": status,
               "metadata": _redact(metadata), "diagnostics": _redact(issues), "files": entries,
               "limitations": ["A deployment report records files and checks; it does not prove all application features work."]}
    index = 1
    while True:
        suffix = "" if index == 1 else f"-{index}"
        json_path = package / f"QtPackageTool-report{suffix}.json"
        html_path = json_path.with_suffix(".html")
        if not html_path.exists():
            try:
                stream = json_path.open("x", encoding="utf-8", newline="\n")
                break
            except FileExistsError:
                pass
        index += 1
    try:
        with stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, default=str)
            stream.write("\n")
        rows = "".join(f"<tr><td>{html.escape(item['path'])}</td><td>{item['size']}</td><td><code>{item['sha256']}</code></td><td>{html.escape(str(item['source']))}</td></tr>" for item in entries)
        messages = "".join(f"<li><strong>{html.escape(str(issue.get('severity', 'info')))}</strong>: {html.escape(str(issue.get('message', issue)))}</li>" for issue in _redact(issues))
        document = ("<!doctype html><html lang=\"en\"><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width\">"
                    "<title>Qt Package Tool deployment report</title><style>body{font:15px system-ui;max-width:1200px;margin:32px auto;padding:0 20px;color:#242424}"
                    "table{width:100%;border-collapse:collapse}th,td{text-align:left;vertical-align:top;border-bottom:1px solid #ddd;padding:8px;overflow-wrap:anywhere}"
                    "code{font-size:11px}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f4f4;padding:16px}</style>"
                    f"<h1>Deployment report</h1><p>Status: {html.escape(status)}</p>"
                    f"<pre>{html.escape(json.dumps(payload['metadata'], ensure_ascii=False, indent=2, default=str))}</pre>"
                    f"<h2>Checks</h2><ul>{messages}</ul><h2>Files</h2><table><tr><th>Path</th><th>Bytes</th><th>SHA-256</th><th>Source</th></tr>{rows}</table>"
                    "<p>Startup checks do not verify every feature or replace testing on a clean target system.</p></html>")
        with html_path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(document)
    except BaseException:
        json_path.unlink(missing_ok=True)
        raise
    return json_path
