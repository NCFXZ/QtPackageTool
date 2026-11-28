# SPDX-License-Identifier: GPL-3.0-or-later
"""Streaming, per-task logs independent of the bounded on-screen document."""

import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.paths import APP_DIR, IS_COMPILED
from deployment.redaction_stream import RedactedLines


class TaskLog:
    def __init__(self, directory: Path | None = None):
        self.path = None
        self._stream = None
        self.failed = False
        self._redactor = RedactedLines()
        folders = [directory] if directory is not None else (
            ([] if IS_COMPILED else [APP_DIR / "logs" / "tasks"])
            + [Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "QtPackageTool" / "logs" / "tasks"]
        )
        for folder in folders:
            try:
                folder.mkdir(parents=True, exist_ok=True)
                name = datetime.now(timezone.utc).strftime("qt-task-%Y%m%d-%H%M%S-") + uuid4().hex[:10] + ".log"
                self.path = folder / name
                self._stream = self.path.open("x", encoding="utf-8", newline="\n")
                break
            except OSError:
                self.path = None
        self.failed = self._stream is None

    def write(self, text: str) -> None:
        if self._stream is None:
            return
        try:
            self._stream.write(self._redactor.feed(text))
            self._stream.flush()
        except OSError:
            self.failed = True
            self.close()

    def close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.write(self._redactor.feed("", final=True))
                self._stream.close()
            except OSError:
                self.failed = True
            self._stream = None
