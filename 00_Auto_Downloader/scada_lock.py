"""
scada_lock.py  —  one SCADA user at a time, across programs
============================================================
The zenon SCADA client allows a single instance, and every automation that
clicks in it (Tracker Sync, Auto Downloader, ...) must have it to itself.
All of them use this module (keep the copies identical):

    lock = ScadaLock("Tracker Sync")
    if lock.acquire("read 370 trackers", timeout=600, priority=True):
        try:
            ...drive SCADA...
        finally:
            lock.release()

How it works
* A Windows named mutex  Local\\SCADA_WebClient_GUI  — only one holder.  If the
  holder crashes Windows frees it automatically (WAIT_ABANDONED → we take it).
* priority=True (time-critical jobs, e.g. Tracker Sync at HH:00/HH:30) also
  holds  Local\\SCADA_WebClient_Priority  while waiting.  Long-running programs
  check  lock.priority_requested()  and do not start a new step while it is set.
* Owner info (app, task, pid, since) is written to
  %LOCALAPPDATA%\\SCADA_GUI_Lock\\owner.json  for logs / status displays.

Windows mutexes belong to the thread that acquired them: release from the
same thread.  Pure ctypes — no extra dependencies (works in PyInstaller exes).
"""

from __future__ import annotations

import ctypes
import json
import os
import threading
import time
from ctypes import wintypes
from datetime import datetime

LOCK_NAME     = "Local\\SCADA_WebClient_GUI"
PRIORITY_NAME = "Local\\SCADA_WebClient_Priority"
STATE_DIR     = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "SCADA_GUI_Lock")
OWNER_FILE    = os.path.join(STATE_DIR, "owner.json")

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateMutexW.restype = wintypes.HANDLE
_k32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
_k32.WaitForSingleObject.restype = wintypes.DWORD
_k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
_k32.ReleaseMutex.argtypes = (wintypes.HANDLE,)

WAIT_OBJECT_0, WAIT_ABANDONED, WAIT_TIMEOUT = 0x0, 0x80, 0x102


def _mutex(name: str):
    h = _k32.CreateMutexW(None, False, name)
    if not h:
        raise OSError(ctypes.get_last_error(), f"CreateMutex {name} failed")
    return h


def _take(h, ms: int) -> bool:
    return _k32.WaitForSingleObject(h, ms) in (WAIT_OBJECT_0, WAIT_ABANDONED)


def read_owner() -> dict:
    try:
        with open(OWNER_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


class ScadaLock:
    def __init__(self, app: str):
        self.app = app
        self._h = _mutex(LOCK_NAME)
        self._hp = _mutex(PRIORITY_NAME)
        self.held = False
        self._thread = None

    # ── status ────────────────────────────────────────────────────────────────
    def owner(self) -> dict:
        """Who holds SCADA right now ({} if free / unknown)."""
        if self.held:
            return read_owner()
        if _take(self._h, 0):                    # free → give it straight back
            _k32.ReleaseMutex(self._h)
            return {}
        return read_owner()

    def owner_text(self) -> str:
        o = self.owner()
        return f"{o.get('app', 'another program')} ({o.get('task', '')})".replace(" ()", "") if o else ""

    def priority_requested(self) -> bool:
        """True while a time-critical job is waiting for SCADA."""
        if _take(self._hp, 0):
            _k32.ReleaseMutex(self._hp)
            return False
        return True

    # ── acquire / release ─────────────────────────────────────────────────────
    def acquire(self, task: str = "", timeout: float | None = None, priority: bool = False,
                should_stop=None, on_wait=None, poll: float = 1.0) -> bool:
        """Wait until SCADA is free and take it.  Returns False on timeout or
        when should_stop() returns True.  on_wait(owner_text, waited_s) is
        called about every `poll` seconds while waiting."""
        if self.held:
            return True
        t0 = time.time()
        has_prio = priority and _take(self._hp, 0)
        try:
            while True:
                if priority and not has_prio:
                    has_prio = _take(self._hp, 0)   # another priority job waits first
                # non-priority callers yield while a priority job is waiting
                if (priority or not self.priority_requested()) and _take(self._h, int(poll * 1000)):
                    self.held = True
                    self._thread = threading.get_ident()
                    self._write_owner(task)
                    return True
                if not priority and self.priority_requested():
                    time.sleep(poll)
                waited = time.time() - t0
                if should_stop and should_stop():
                    return False
                if timeout is not None and waited >= timeout:
                    return False
                if on_wait:
                    try:
                        on_wait(self.owner_text(), waited)
                    except Exception:
                        pass
        finally:
            if has_prio:
                _k32.ReleaseMutex(self._hp)

    def release(self):
        # a Windows mutex can only be released by the thread that took it
        if not self.held or self._thread != threading.get_ident():
            return
        self.held = False
        try:
            if read_owner().get("pid") == os.getpid():
                os.remove(OWNER_FILE)
        except Exception:
            pass
        _k32.ReleaseMutex(self._h)

    def _write_owner(self, task: str):
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            with open(OWNER_FILE, "w", encoding="utf-8") as f:
                json.dump({"app": self.app, "task": task, "pid": os.getpid(),
                           "since": datetime.now().isoformat(timespec="seconds")}, f)
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()


if __name__ == "__main__":
    o = read_owner()
    lk = ScadaLock("status check")
    print("SCADA is", f"in use by {lk.owner_text()} since {o.get('since')}" if lk.owner() else "free",
          "| priority job waiting" if lk.priority_requested() else "")
