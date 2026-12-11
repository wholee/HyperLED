"""Minimal ``psutil`` compatibility layer with a stdlib ``/proc`` fallback.

Decky Loader bundles ``psutil``, whereas standalone Linux desktop installs
(CachyOS, Bazzite, etc.) may run with only the Python standard library. This
module re-exports ``psutil`` verbatim when installed and falls back to a
small Linux ``/proc`` implementation covering the exact subset used by
``processes.py`` and ``network_db.py``.
"""

from __future__ import annotations

import os
import signal
import time
from collections import namedtuple
from pathlib import Path

try:
    import psutil as _psutil  # type: ignore

    NoSuchProcess = _psutil.NoSuchProcess
    AccessDenied = _psutil.AccessDenied
    TimeoutExpired = _psutil.TimeoutExpired
    STATUS_ZOMBIE = _psutil.STATUS_ZOMBIE
    Process = _psutil.Process
    process_iter = _psutil.process_iter
    net_if_addrs = _psutil.net_if_addrs
    net_if_stats = _psutil.net_if_stats
    USING_REAL_PSUTIL = True
except ImportError:
    USING_REAL_PSUTIL = False
    STATUS_ZOMBIE = "zombie"
    _CLK_TCK = float(os.sysconf("SC_CLK_TCK")) if hasattr(os, "sysconf") else 100.0
    _CpuTimes = namedtuple("pcputimes", ["user", "system", "children_user", "children_system"])

    class NoSuchProcess(Exception):
        pass

    class AccessDenied(Exception):
        pass

    class TimeoutExpired(Exception):
        pass

    def _read_stat_fields(pid: int) -> tuple[str, int, float, float]:
        """Return ``(state_char, ppid, utime_s, stime_s)`` from ``/proc/<pid>/stat``."""
        try:
            raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            raise NoSuchProcess(pid)
        except PermissionError:
            raise AccessDenied(pid)
        except OSError:
            raise NoSuchProcess(pid)

        rparen = raw.rfind(")")
        if rparen < 0:
            raise NoSuchProcess(pid)
        fields = raw[rparen + 2 :].split()
        if len(fields) < 13:
            raise NoSuchProcess(pid)
        state = fields[0]
        ppid = int(fields[1])
        utime = int(fields[11]) / _CLK_TCK
        stime = int(fields[12]) / _CLK_TCK
        return state, ppid, utime, stime

    def _read_cmdline(pid: int) -> list[str]:
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        except FileNotFoundError:
            raise NoSuchProcess(pid)
        except PermissionError:
            raise AccessDenied(pid)
        except OSError:
            raise NoSuchProcess(pid)
        if not raw:
            return []
        parts = raw.split(b"\x00")
        if parts and parts[-1] == b"":
            parts.pop()
        return [p.decode("utf-8", errors="replace") for p in parts]

    class Process:
        def __init__(self, pid: int):
            self.pid = int(pid)
            self.info: dict = {}
            if not Path(f"/proc/{self.pid}").exists():
                raise NoSuchProcess(self.pid)

        def is_running(self) -> bool:
            return Path(f"/proc/{self.pid}/stat").exists()

        def status(self) -> str:
            state, _, _, _ = _read_stat_fields(self.pid)
            return STATUS_ZOMBIE if state == "Z" else "running"

        def ppid(self) -> int:
            _, parent_pid, _, _ = _read_stat_fields(self.pid)
            return parent_pid

        def cmdline(self) -> list[str]:
            return _read_cmdline(self.pid)

        def cpu_times(self):
            _, _, utime, stime = _read_stat_fields(self.pid)
            return _CpuTimes(utime, stime, 0.0, 0.0)

        def terminate(self) -> None:
            try:
                os.kill(self.pid, signal.SIGTERM)
            except ProcessLookupError:
                raise NoSuchProcess(self.pid)
            except PermissionError:
                raise AccessDenied(self.pid)

        def kill(self) -> None:
            try:
                os.kill(self.pid, signal.SIGKILL)
            except ProcessLookupError:
                raise NoSuchProcess(self.pid)
            except PermissionError:
                raise AccessDenied(self.pid)

        def wait(self, timeout: float | None = None) -> int | None:
            deadline = None if timeout is None else (time.monotonic() + float(timeout))
            while True:
                try:
                    if not self.is_running() or self.status() == STATUS_ZOMBIE:
                        return 0
                except NoSuchProcess:
                    return 0
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutExpired(timeout)
                time.sleep(0.05)

    def process_iter(attrs=None):
        attrs = set(attrs or ())
        try:
            entries = os.listdir("/proc")
        except OSError:
            return
        for name in entries:
            if not name.isdigit():
                continue
            pid = int(name)
            try:
                p = Process(pid)
                info: dict = {"pid": pid}
                if "cmdline" in attrs:
                    info["cmdline"] = p.cmdline()
                if "status" in attrs:
                    info["status"] = p.status()
                if "ppid" in attrs:
                    info["ppid"] = p.ppid()
                p.info = info
                yield p
            except (NoSuchProcess, AccessDenied, OSError):
                continue

    def net_if_addrs() -> dict:
        return {}

    def net_if_stats() -> dict:
        return {}
