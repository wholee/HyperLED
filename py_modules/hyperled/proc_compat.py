"""Pure-stdlib Linux ``/proc`` fallback when ``psutil`` is unavailable.

Decky Loader's bundled Python includes ``psutil``, whereas stock SteamOS's
system ``/usr/bin/python3`` (used by ``main.py --standalone-desktop`` when Decky
Loader itself is unavailable) is not guaranteed to have ``python-psutil``
installed. Importing ``psutil`` through this module uses native ``psutil``
whenever installed and transparently falls back to lightweight ``/proc`` parsing
on bare system Python.
"""

from __future__ import annotations

import os
import signal
import socket
import time
from collections import namedtuple
from pathlib import Path
from typing import Any, Iterator

try:
    import psutil as _real_psutil  # type: ignore
except ImportError:
    _real_psutil = None

if _real_psutil is not None:
    psutil = _real_psutil
else:
    _CpuTimes = namedtuple("pcputimes", ["user", "system"])
    _SnicAddr = namedtuple("snicaddr", ["family", "address"])
    _SnicStats = namedtuple("snicstats", ["isup"])
    _CLK_TCK = float(os.sysconf("SC_CLK_TCK")) if hasattr(os, "sysconf") else 100.0

    class NoSuchProcess(Exception):
        pass

    class AccessDenied(Exception):
        pass

    class TimeoutExpired(Exception):
        pass

    STATUS_ZOMBIE = "zombie"

    def _read_proc_stat(pid: int) -> tuple[str, int, float, float]:
        stat_path = Path(f"/proc/{int(pid)}/stat")
        try:
            raw = stat_path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError as exc:
            raise NoSuchProcess(pid) from exc
        except PermissionError as exc:
            raise AccessDenied(pid) from exc
        except OSError as exc:
            raise NoSuchProcess(pid) from exc

        rparen = raw.rfind(")")
        if rparen < 0:
            raise NoSuchProcess(pid)
        fields = raw[rparen + 2 :].split()
        state_ch = fields[0] if len(fields) > 0 else "R"
        ppid = int(fields[1]) if len(fields) > 1 else 0
        utime = (int(fields[11]) / _CLK_TCK) if len(fields) > 11 else 0.0
        stime = (int(fields[12]) / _CLK_TCK) if len(fields) > 12 else 0.0
        status = STATUS_ZOMBIE if state_ch == "Z" else "running"
        return status, ppid, utime, stime

    class Process:
        def __init__(self, pid: int) -> None:
            self.pid = int(pid)
            self.info: dict[str, Any] = {}
            _read_proc_stat(self.pid)

        def is_running(self) -> bool:
            try:
                _read_proc_stat(self.pid)
                return True
            except NoSuchProcess:
                return False

        def status(self) -> str:
            st, _, _, _ = _read_proc_stat(self.pid)
            return st

        def cpu_times(self) -> _CpuTimes:
            _, _, ut, st = _read_proc_stat(self.pid)
            return _CpuTimes(ut, st)

        def terminate(self) -> None:
            try:
                os.kill(self.pid, signal.SIGTERM)
            except ProcessLookupError as exc:
                raise NoSuchProcess(self.pid) from exc

        def kill(self) -> None:
            try:
                os.kill(self.pid, signal.SIGKILL)
            except ProcessLookupError as exc:
                raise NoSuchProcess(self.pid) from exc

        def wait(self, timeout: float | None = None) -> int:
            deadline = None if timeout is None else (time.monotonic() + float(timeout))
            while True:
                try:
                    st, _, _, _ = _read_proc_stat(self.pid)
                    if st == STATUS_ZOMBIE:
                        return 0
                except NoSuchProcess:
                    return 0
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutExpired(timeout)
                time.sleep(0.05)

    class _FallbackPsutil:
        NoSuchProcess = NoSuchProcess
        AccessDenied = AccessDenied
        TimeoutExpired = TimeoutExpired
        STATUS_ZOMBIE = STATUS_ZOMBIE
        Process = Process

        @staticmethod
        def process_iter(attrs: list[str] | None = None) -> Iterator[Process]:
            want = set(attrs or ())
            proc_root = Path("/proc")
            if not proc_root.is_dir():
                return
            for entry in proc_root.iterdir():
                if not entry.name.isdigit():
                    continue
                pid = int(entry.name)
                try:
                    p = Process(pid)
                    info: dict[str, Any] = {}
                    if "pid" in want:
                        info["pid"] = pid
                    if "ppid" in want or "status" in want:
                        st, ppid, _, _ = _read_proc_stat(pid)
                        if "ppid" in want:
                            info["ppid"] = ppid
                        if "status" in want:
                            info["status"] = st
                    if "cmdline" in want:
                        raw_cmd = (entry / "cmdline").read_bytes()
                        parts = [
                            s.decode("utf-8", errors="replace")
                            for s in raw_cmd.split(b"\x00")
                            if s
                        ]
                        info["cmdline"] = parts
                    p.info = info
                    yield p
                except (NoSuchProcess, AccessDenied, OSError):
                    continue

        @staticmethod
        def net_if_addrs() -> dict[str, list[_SnicAddr]]:
            return {}

        @staticmethod
        def net_if_stats() -> dict[str, _SnicStats]:
            return {}

    psutil = _FallbackPsutil()
