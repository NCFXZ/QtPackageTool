# SPDX-License-Identifier: GPL-3.0-or-later

"""Named project settings and portable, sanitized exports independent of UI."""

import copy
import json
import os
import subprocess
import tempfile
from pathlib import Path

from build.options import BuildOptions
from deployment.reports import redact_metadata


MAX_BYTES = 1024 * 1024
MAX_PROFILES = 128
PATH_FIELDS = ("project", "output", "kit", "compiler")
OPTION_PATHS = ("toolchain_file", "qml_source", "smoke_working_directory", "installer_icon", "license_file",
                "runtime_redist", "sign_tool", "sign_certificate")
SESSION_FIELDS = {*PATH_FIELDS, "options", "release", "clean", "dependencies", "external", "jobs", "keep_build"}


def _name(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 80 or any(ord(char) < 32 for char in value):
        raise ValueError("A profile name must contain 1 to 80 printable characters.")
    return value.strip()


def validate_session(value: dict) -> dict:
    if not isinstance(value, dict) or set(value) - SESSION_FIELDS:
        raise ValueError("The project profile contains unsupported fields.")
    value = copy.deepcopy(value)
    for key in PATH_FIELDS:
        if key in value and (not isinstance(value[key], str) or any(ord(char) < 32 for char in value[key])):
            raise ValueError(f"Profile {key} must be a single-line path.")
    value["options"] = BuildOptions.from_dict(value.get("options")).to_dict()
    for key in ("release", "clean", "keep_build"):
        if key in value and not isinstance(value[key], bool):
            raise ValueError(f"Profile {key} must be a boolean.")
    dependencies = value.get("dependencies", [])
    if not isinstance(dependencies, list) or len(dependencies) > 1024 or not all(isinstance(item, str) for item in dependencies):
        raise ValueError("Profile dependencies must be a list of names.")
    external = value.get("external", [])
    if not isinstance(external, list) or len(external) > 10000:
        raise ValueError("Profile resources must be an array with at most 10000 entries.")
    for index, entry in enumerate(external):
        if isinstance(entry, (list, tuple)):
            valid = len(entry) == 2 and all(isinstance(item, str) for item in entry)
        elif isinstance(entry, dict):
            valid = (not set(entry) - {"Source", "Destination", "Type", "Import"}
                     and all(isinstance(entry.get(key), str) for key in ("Source", "Destination"))
                     and all(isinstance(item, str) for item in entry.values()))
        else:
            valid = False
        if not valid:
            raise ValueError("Every profile resource requires source and destination strings.")
        if isinstance(entry, tuple):
            external[index] = list(entry)
    if "jobs" in value and (isinstance(value["jobs"], bool) or not isinstance(value["jobs"], int) or not 1 <= value["jobs"] <= 1024):
        raise ValueError("Profile jobs must be between 1 and 1024.")
    if len(json.dumps(value, ensure_ascii=False).encode("utf-8")) > MAX_BYTES:
        raise ValueError("The project profile exceeds 1 MiB.")
    return value


def _read(path):
    with Path(path).open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("The profile file exceeds 1 MiB.")
    try:
        return json.loads(data.decode("utf-8-sig"))
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("The profile file is invalid or nested too deeply.") from exc


def _write(path, value, *, exclusive=False):
    path = Path(path)
    encoded = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    if len(encoded.encode("utf-8")) > MAX_BYTES:
        raise ValueError("The profile file exceeds 1 MiB.")
    if exclusive:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(encoded)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".qt-profiles-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def _paths(session, base: Path, *, portable=False):
    session = validate_session(session)
    def convert(value):
        if not value:
            return value
        path = Path(value).expanduser()
        if portable:
            try:
                return os.path.relpath(path.resolve(), base)
            except ValueError:  # Different Windows drives cannot be made relative.
                return str(path.resolve())
        return str(path if path.is_absolute() else (base / path).resolve())
    for key in PATH_FIELDS:
        if session.get(key):
            session[key] = convert(session[key])
    for key in OPTION_PATHS:
        if session["options"].get(key):
            session["options"][key] = convert(session["options"][key])
    session["options"]["dependency_paths"] = [convert(path) for path in session["options"]["dependency_paths"]]
    for entry in session.get("external", []):
        if isinstance(entry, dict):
            entry["Source"] = convert(entry["Source"])
        else:
            entry[0] = convert(entry[0])
    return session


class ProfileStore:
    def __init__(self, path: Path | None = None):
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
        self.path = Path(path) if path is not None else local / "QtPackageTool" / "profiles.json"

    def _load(self):
        if not self.path.exists():
            return {}
        document = _read(self.path)
        if (not isinstance(document, dict) or type(document.get("schema")) is not int or document.get("schema") != 1
            or not isinstance(document.get("profiles"), dict) or len(document["profiles"]) > MAX_PROFILES):
            raise ValueError("The profile store has an unsupported format.")
        return {_name(name): validate_session(session) for name, session in document["profiles"].items()}

    def names(self) -> list[str]:
        return sorted(self._load(), key=str.casefold)

    def get(self, name: str) -> dict:
        try:
            return copy.deepcopy(self._load()[_name(name)])
        except KeyError as exc:
            raise ValueError("The selected project profile does not exist.") from exc

    def save(self, name: str, session: dict) -> None:
        profiles = self._load()
        profiles[_name(name)] = redact_metadata(validate_session(session))
        if len(profiles) > MAX_PROFILES:
            raise ValueError("At most 128 project profiles can be saved.")
        _write(self.path, {"schema": 1, "profiles": profiles})

    def delete(self, name: str) -> None:
        profiles = self._load()
        profiles.pop(_name(name), None)
        _write(self.path, {"schema": 1, "profiles": profiles})


def export_session(session: dict, path: Path, *, name="Project") -> None:
    path = Path(path).resolve()
    portable = _paths(session, path.parent, portable=True)
    _write(path, {"schema": 1, "name": _name(name), "session": redact_metadata(portable)}, exclusive=True)


def load_profile(path: Path) -> tuple[str, dict]:
    path = Path(path).resolve()
    document = _read(path)
    if not isinstance(document, dict) or type(document.get("schema")) is not int or document.get("schema") != 1 or set(document) - {"schema", "name", "session"}:
        raise ValueError("The exported profile has an unsupported format.")
    return _name(document.get("name")), _paths(document.get("session"), path.parent)


def session_to_job(session: dict) -> dict:
    session = validate_session(session)
    if not all(session.get(key) for key in ("project", "kit", "output")):
        raise ValueError("Select a project, Qt kit and output folder before exporting a job.")
    external = [entry if isinstance(entry, dict) else {"Source": entry[0], "Destination": entry[1], "Type": "Copy Only"}
                for entry in session.get("external", [])]
    if session.get("dependencies") and not any(entry.get("Type") != "Copy Only" for entry in external):
        raise ValueError("Export requires the selected Qt dependencies to be resolved to resources.")
    return {"project": session["project"], "qt": session["kit"], "output": session["output"],
            "compiler": session.get("compiler") or None, "options": session["options"], "external": external,
            "keep_build": session.get("keep_build", not session.get("clean", False)),
            **({"jobs": session["jobs"]} if "jobs" in session else {})}


def export_batch(session: dict, path: Path) -> None:
    portable = _paths(session, Path(path).resolve().parent, portable=True)
    _write(path, {"jobs": [redact_metadata(session_to_job(portable))]}, exclusive=True)


def cli_command(session: dict, *, executable="QtPackageTool") -> str:
    job = session_to_job(redact_metadata(validate_session(session)))
    options = job["options"]
    command = "targets" if options["list_targets"] else options["mode"]
    arguments = [executable, command, job["project"], "--qt", job["qt"], "--output", job["output"]]
    if job["compiler"]:
        arguments.extend(("--compiler", job["compiler"]))
    if job["keep_build"]:
        arguments.append("--keep-build")
    if "jobs" in job:
        arguments.extend(("--jobs", str(job["jobs"])))
    defaults = BuildOptions().to_dict()
    aliases = {"configuration": "config", "targets": "target", "cmake_arguments": "cmake-arg", "qmake_arguments": "qmake-arg",
               "toolchain_file": "toolchain", "dependency_paths": "dependency-path", "smoke_arguments": "smoke-arg",
               "output_format": "format", "package_name": "name", "translation_languages": "translation-language",
               "exclude_patterns": "exclude", "installer_languages": "installer-language"}
    for key, value in options.items():
        if key in ("mode", "list_targets", "keep_failed") or value == defaults[key]:
            continue
        flag = "--" + aliases.get(key, key.replace("_", "-"))
        if isinstance(value, bool):
            if value:
                arguments.append(flag)
        elif isinstance(value, (list, tuple)):
            arguments.extend(f"{flag}={item}" for item in value)
        else:
            arguments.append(f"{flag}={value}")
    if not options["keep_failed"]:
        arguments.append("--discard-failed")
    for resource in job["external"]:
        arguments.append("--resource=" + json.dumps(resource, ensure_ascii=False))
    return subprocess.list2cmdline(arguments)
