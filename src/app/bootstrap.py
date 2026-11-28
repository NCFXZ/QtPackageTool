# SPDX-License-Identifier: GPL-3.0-or-later

"""Initialize the application and enter its Qt event loop."""

import sys

from loguru import logger

from .metadata import APP_NAME, APP_VERSION
from .runtime_gate import application_guard
from .runtime import RESOURCE_DIR, configure_logging, configure_windows_identity, exception_handler


def run() -> int:
    with application_guard() as allowed:
        if allowed:
            return _run_application()
        _show_update_in_progress()
        return 0


def _show_update_in_progress() -> None:
    """Explain the gate without loading the application or creating its windows."""
    import ctypes
    from PyQt6.QtCore import QLocale, QSettings
    from .localization import preferred_language, tr
    language = QSettings("QtPackageTool", "QtPackageTool").value("language", "", type=str)
    language = language or preferred_language(QLocale.system())
    message = tr("An application update is in progress. Try again after it finishes.")
    if language == "zh_CN":
        message = "正在更新应用，请在更新完成后重试。"
    ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x40)


def _run_application() -> int:
    configure_logging()
    sys.excepthook = exception_handler
    configure_windows_identity()
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtGui import QIcon

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setWindowIcon(QIcon(str(RESOURCE_DIR / "images" / "logo.ico")))
    from .controller import QtPackage

    w = QtPackage()
    w.ui.show()
    result = app.exec()
    logger.info("Program exited")
    return result
