# SPDX-License-Identifier: GPL-3.0-or-later
"""Redact complete lines so a pipe boundary cannot expose a split secret."""

from deployment.reports import sanitize_text


class RedactedLines:
    LIMIT = 64 * 1024

    def __init__(self):
        self.pending = ""
        self.discarding = False

    def feed(self, text: str, *, final=False) -> str:
        result = []
        for piece in text.splitlines(keepends=True):
            complete = piece.endswith(("\n", "\r"))
            if not self.discarding:
                self.pending += piece
                if len(self.pending) > self.LIMIT:
                    # Do not split a possible credential at the size boundary.
                    result.append("[Oversized log line omitted for bounded secret filtering]\n")
                    self.pending = ""
                    self.discarding = not complete
                elif complete:
                    result.append(sanitize_text(self.pending))
                    self.pending = ""
            elif complete:
                self.discarding = False
        if final and self.pending:
            result.append(sanitize_text(self.pending))
            self.pending = ""
        return "".join(result)
