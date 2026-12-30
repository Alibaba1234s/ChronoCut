"""Per-job process tracking: every FFmpeg / Blender / HLAE / CS2 process belongs to exactly one job.

Cancelling a job stops only the processes that job started. A CS2 the user opened is never touched.
"""
from __future__ import annotations

import csv
import io
import os
import subprocess
import threading
import time
from typing import Any, Callable

NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
# Heavy CPU work runs below normal priority so the PC stays usable.
LOW_PRIORITY = NO_WINDOW | (subprocess.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 0)

_lock = threading.Lock()
_procs: dict[str, set[subprocess.Popen]] = {}
_cs2_pids: dict[str, set[int]] = {}
_cancelled: set[str] = set()


class JobCancelled(Exception):
    """Raised inside a worker once its job was cancelled."""


def is_cancelled(job_id: str | None) -> bool:
    return bool(job_id) and job_id in _cancelled


def check_cancelled(job_id: str | None) -> None:
    if is_cancelled(job_id):
        raise JobCancelled("İptal edildi")


def track(job_id: str | None, proc: subprocess.Popen) -> None:
    if not job_id:
        return
    with _lock:
        _procs.setdefault(job_id, set()).add(proc)
    if is_cancelled(job_id):
        _kill(proc)


def _untrack(job_id: str | None, proc: subprocess.Popen) -> None:
    if not job_id:
        return
    with _lock:
        _procs.get(job_id, set()).discard(proc)


def _kill(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def run(
    job_id: str | None,
    cmd: list[str],
    timeout: float = 3600.0,
    check: bool = False,
    on_line: Callable[[str], None] | None = None,
) -> subprocess.CompletedProcess:
    """Like subprocess.run, but cancellable. Both pipes are drained, so FFmpeg can never block on a full one."""
    check_cancelled(job_id)
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", creationflags=LOW_PRIORITY,
    )
    track(job_id, proc)
    out: list[str] = []
    err: list[str] = []

    def drain(stream: Any, sink: list[str], callback: Callable[[str], None] | None) -> None:
        for line in stream:
            sink.append(line)
            if len(sink) > 600:
                del sink[:300]
            if callback:
                try:
                    callback(line.strip())
                except Exception:
                    pass

    threads = [
        threading.Thread(target=drain, args=(proc.stdout, out, on_line), daemon=True),
        threading.Thread(target=drain, args=(proc.stderr, err, None), daemon=True),
    ]
    for t in threads:
        t.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill(proc)
        proc.wait(timeout=10)
        raise RuntimeError(f"İşlem {int(timeout)} saniyede bitmedi: {os.path.basename(cmd[0])}")
    finally:
        for t in threads:
            t.join(timeout=5)
        _untrack(job_id, proc)
    check_cancelled(job_id)
    res = subprocess.CompletedProcess(cmd, proc.returncode, "".join(out), "".join(err))
    if check and proc.returncode != 0:
        raise RuntimeError(f"{os.path.basename(cmd[0])} hatası (kod {proc.returncode}): {res.stderr[-400:] or res.stdout[-400:]}")
    return res


# ---------------- CS2 ownership ----------------
def running_cs2_pids() -> set[int]:
    try:
        res = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq cs2.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, errors="replace", timeout=8, creationflags=NO_WINDOW,
        )
    except Exception:
        return set()
    pids: set[int] = set()
    for row in csv.reader(io.StringIO(res.stdout or "")):
        if len(row) > 1 and row[0].lower() == "cs2.exe" and row[1].isdigit():
            pids.add(int(row[1]))
    return pids


def _command_line(pid: int) -> str:
    """Command line of a process, or an empty string if Windows does not show it."""
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"],
            capture_output=True, text=True, errors="replace", timeout=15, creationflags=NO_WINDOW,
        )
        return (res.stdout or "").strip()
    except Exception:
        return ""


def claim_cs2(job_id: str, before: set[int], marker: str) -> set[int]:
    """Register the cs2.exe this job launched.

    It must be new since launch, and its command line must name this job's CFG. If Windows
    hides the command line, a new process after an empty start counts as ours.
    """
    owned: set[int] = set()
    for pid in running_cs2_pids() - before:
        line = _command_line(pid)
        if marker in line or (not line and not before):
            owned.add(pid)
    if owned:
        with _lock:
            _cs2_pids.setdefault(job_id, set()).update(owned)
    return owned


def owned_cs2_running(job_id: str) -> bool:
    with _lock:
        mine = set(_cs2_pids.get(job_id, set()))
    return bool(mine & running_cs2_pids())


def kill_owned_cs2(job_id: str) -> None:
    with _lock:
        mine = set(_cs2_pids.get(job_id, set()))
    for pid in mine & running_cs2_pids():
        try:
            # Both filters must match, so a reused PID of another program is safe.
            subprocess.run(
                ["taskkill", "/F", "/FI", f"PID eq {pid}", "/FI", "IMAGENAME eq cs2.exe"],
                capture_output=True, timeout=8, creationflags=NO_WINDOW,
            )
        except Exception:
            pass


def cancel(job_id: str) -> None:
    _cancelled.add(job_id)
    with _lock:
        procs = list(_procs.get(job_id, set()))
    for p in procs:
        _kill(p)
    kill_owned_cs2(job_id)


def finish(job_id: str) -> None:
    """Forget a finished job's processes. The cancelled mark stays, so late updates cannot revive it."""
    with _lock:
        _procs.pop(job_id, None)
        _cs2_pids.pop(job_id, None)


def sleep(job_id: str | None, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        check_cancelled(job_id)
        time.sleep(min(0.25, max(0.0, end - time.time())))
