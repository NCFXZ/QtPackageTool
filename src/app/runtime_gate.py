# SPDX-License-Identifier: GPL-3.0-or-later

"""Keep GUI and headless sessions visible to the independent updater."""

import os
from contextlib import contextmanager

from app.metadata import APPLICATION_MUTEX, UPDATE_MUTEX


@contextmanager
def application_guard():
    """Hold a presence handle without preventing concurrent application jobs.

    Publish our presence before checking the worker, so a simultaneous update
    observes this session or the session observes the update's worker lock.
    """
    if os.name != "nt":
        yield True
        return
    import pywintypes
    import win32event
    try:
        application = win32event.CreateMutex(None, False, APPLICATION_MUTEX)
    except pywintypes.error as exc:
        raise RuntimeError(f"Could not register this application session: {exc}") from exc
    try:
        try:
            worker = win32event.OpenMutex(0x00100000, False, UPDATE_MUTEX)
        except pywintypes.error as exc:
            if exc.winerror != 2:
                raise RuntimeError(f"Could not check the update worker: {exc}") from exc
            allowed = True
        else:
            worker.Close()
            allowed = False
        yield allowed
    finally:
        application.Close()
