# SPDX-License-Identifier: GPL-3.0-or-later

import json
import os
from datetime import datetime, timezone

from loguru import logger
from PyQt6.QtCore import QByteArray, QCoreApplication, QLocale, QObject, QSettings, pyqtSignal

from app.localization import load_translators, preferred_language


THEME_CHOICES = ("system", "light", "dark")
CPU_COUNT = os.cpu_count() or 8
AUTO_JOBS = 0
# Automatic uses every CPU core; the fixed choices are powers of two up to the core count.
JOB_CHOICES = (AUTO_JOBS, *(2 ** power for power in range(10) if 2 ** power <= CPU_COUNT))
# Seconds without build output before the log reminds the user that the build is still running.
IDLE_WARNING_CHOICES = (60, 120, 300, 600, 1800)
DEFAULT_IDLE_WARNING = 120


class AppPreferences(QObject):
    language_changed = pyqtSignal()
    theme_changed = pyqtSignal(str)
    auto_download_updates_changed = pyqtSignal(bool)

    def __init__(self, resources, storage: QSettings | None = None, locale: QLocale | None = None):
        super().__init__()
        self._storage = storage if storage is not None else QSettings("QtPackageTool", "QtPackageTool")
        self._resources = resources
        self._translators = []
        saved_language = self._storage.value("language", "", type=str)
        self.language = (
            saved_language if saved_language in ("en", "zh_CN")
            else preferred_language(locale if locale is not None else QLocale.system())
        )
        saved_theme = self._storage.value("theme", "system", type=str)
        self.theme = saved_theme if saved_theme in THEME_CHOICES else "system"
        saved_jobs = str(self._storage.value("build/jobs", AUTO_JOBS))
        try:
            jobs = int(saved_jobs) if saved_jobs.isdecimal() else AUTO_JOBS
        except ValueError:
            jobs = AUTO_JOBS
        self.jobs = jobs if jobs in JOB_CHOICES else AUTO_JOBS
        saved_idle = str(self._storage.value("build/idleWarning", DEFAULT_IDLE_WARNING))
        try:
            idle = int(saved_idle) if len(saved_idle) < 10 and saved_idle.isdecimal() else DEFAULT_IDLE_WARNING
        except ValueError:
            idle = DEFAULT_IDLE_WARNING
        self.idle_warning = idle if idle in IDLE_WARNING_CHOICES else DEFAULT_IDLE_WARNING
        self.auto_download_updates = self._storage.value("updates/autoDownload", True, type=bool)
        if not self._install_language(self.language):
            self.language = "en"

    def _install_language(self, language: str) -> bool:
        try:
            translators = load_translators(language, self._resources)
        except RuntimeError as exc:
            logger.warning(str(exc))
            return False
        app = QCoreApplication.instance()
        for translator in self._translators:
            app.removeTranslator(translator)
        for translator in translators:
            app.installTranslator(translator)
        self._translators = translators
        return True

    def select_language(self, language: str) -> None:
        if language in ("en", "zh_CN") and language != self.language:
            if self._install_language(language):
                self.language = language
                self._storage.setValue("language", language)
                self._storage.sync()
            self.language_changed.emit()

    def project_session(self) -> dict:
        try:
            session = json.loads(self._storage.value("project/session", "", type=str) or "{}")
        except (ValueError, RecursionError):
            return {}
        return session if isinstance(session, dict) else {}

    def save_project_session(self, session: dict) -> None:
        from deployment.reports import redact_metadata
        self._storage.setValue("project/session", json.dumps(redact_metadata(session), ensure_ascii=False))
        self._storage.sync()

    def verification_records(self) -> dict:
        try:
            value = self._storage.value("toolchains/verification", "{}", type=str)
            data = json.loads(value) if len(value) <= 1024 * 1024 else {}
        except (ValueError, RecursionError):
            return {}
        return data if isinstance(data, dict) else {}

    def save_verification(self, record: dict) -> None:
        records = self.verification_records()
        key = str(record.get("key", ""))
        if not key:
            return
        previous = records.pop(key, {})
        modules = dict(previous.get("modules", {})) if isinstance(previous, dict) else {}
        for name, result in record.get("modules", {}).items():
            if isinstance(result, dict):
                modules[name] = {field: result[field] for field in ("compiled", "started", "error") if field in result}
                modules[name]["tested_utc"] = record.get("tested_utc", "")
        records[key] = {"key": key, "tested_utc": record.get("tested_utc", ""),
                        "configuration": record.get("configuration", "Release"), "modules": modules}
        records = dict(list(records.items())[-64:])
        value = json.dumps(records, ensure_ascii=False)
        if len(value) <= 1024 * 1024:
            self._storage.setValue("toolchains/verification", value)
            self._storage.sync()

    @property
    def build_jobs(self) -> int:
        """The number of parallel compile commands, resolving the automatic choice."""
        return CPU_COUNT if self.jobs == AUTO_JOBS else self.jobs

    def select_jobs(self, jobs: int) -> None:
        if jobs in JOB_CHOICES and jobs != self.jobs:
            self.jobs = jobs
            self._storage.setValue("build/jobs", jobs)
            self._storage.sync()

    def select_idle_warning(self, seconds: int) -> None:
        if seconds in IDLE_WARNING_CHOICES and seconds != self.idle_warning:
            self.idle_warning = seconds
            self._storage.setValue("build/idleWarning", seconds)
            self._storage.sync()

    def toolchain_cache(self) -> dict:
        try:
            cache = json.loads(self._storage.value("toolchains/cache", "", type=str) or "{}")
        except (ValueError, RecursionError):
            return {}
        return cache if isinstance(cache, dict) else {}

    def save_toolchain_cache(self, cache: dict) -> None:
        self._storage.setValue("toolchains/cache", json.dumps(cache, ensure_ascii=False))
        self._storage.sync()

    def window_geometry(self) -> QByteArray:
        geometry = self._storage.value("window/geometry")
        return geometry if isinstance(geometry, QByteArray) else QByteArray()

    def save_window_geometry(self, geometry: QByteArray) -> None:
        self._storage.setValue("window/geometry", geometry)
        self._storage.sync()

    def select_theme(self, theme: str) -> None:
        if theme in THEME_CHOICES and theme != self.theme:
            self.theme = theme
            self._storage.setValue("theme", theme)
            self._storage.sync()
            self.theme_changed.emit(theme)

    def select_auto_download_updates(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled != self.auto_download_updates:
            self.auto_download_updates = enabled
            self._storage.setValue("updates/autoDownload", enabled)
            self._storage.sync()
            self.auto_download_updates_changed.emit(enabled)

    def update_check_due(self) -> bool:
        saved = str(self._storage.value("updates/lastCheck", ""))
        try:
            last_check = datetime.fromisoformat(saved)
            age = (datetime.now(timezone.utc) - last_check).total_seconds()
        except (TypeError, ValueError):
            return True
        return not 0 <= age < 86400

    def mark_update_checked(self) -> None:
        self._storage.setValue("updates/lastCheck", datetime.now(timezone.utc).isoformat())
        self._storage.sync()

    def mark_update_pending(self) -> None:
        self._storage.remove("updates/lastCheck")
        self._storage.sync()
