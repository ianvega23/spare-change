"""One writer at a time on the state folder (ledger.jsonl and friends), across threads and processes.

The web app (Sync now), the daily timer and the weekly buy can all run at once. Each reads the ledger, decides,
then appends; without this lock two of them could both record the same purchase. A threading lock covers the web
process; an OS lock on <state>/.lock covers the timer processes. Linux uses flock, Windows msvcrt.locking.
"""
from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

_THREAD_LOCK = threading.Lock()
WAIT_S = 300


class Busy(Exception):
    pass


@contextmanager
def state_lock(state_dir: str, wait_s: float = WAIT_S):
    if not _THREAD_LOCK.acquire(timeout=wait_s):
        raise Busy("another sync or buy is still running")
    try:
        Path(state_dir).mkdir(parents=True, exist_ok=True)
        fd = os.open(os.path.join(state_dir, ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            _os_lock(fd, wait_s)
            try:
                yield
            finally:
                _os_unlock(fd)
        finally:
            os.close(fd)
    finally:
        _THREAD_LOCK.release()


if os.name == "nt":
    import msvcrt

    def _os_lock(fd, wait_s):
        deadline = time.monotonic() + wait_s
        while True:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if time.monotonic() > deadline:
                    raise Busy("another sync or buy is still running") from None
                time.sleep(0.2)

    def _os_unlock(fd):
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _os_lock(fd, wait_s):
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError:
                if time.monotonic() > deadline:
                    raise Busy("another sync or buy is still running") from None
                time.sleep(0.2)

    def _os_unlock(fd):
        fcntl.flock(fd, fcntl.LOCK_UN)
