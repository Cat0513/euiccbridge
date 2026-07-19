"""Cross-process mutual exclusion for AT/QMI hardware access.

Confirmed real-hardware bug this exists to fix: with more than one process
touching the same physical modem at once (a scheduled sms-sync timer and a
manual `device status` call, or -- once a WebUI exists -- a scheduled timer
and an on-demand web request), two `socat`/AT-command invocations can open
the same serial port concurrently and wedge in an uninterruptible (D-state)
kernel wait. Pinning at_port/qmi_device in config (see resolve_device_config)
removed the highest-frequency cause (repeated auto-probing on every call),
but doesn't stop two processes from deliberately hitting the same device at
once -- there's still no OS-level exclusion without this.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import threading
import time
from typing import TYPE_CHECKING, Optional

from .security import SafetyError

if TYPE_CHECKING:
    from .config import Config

LOCK_DIR = "/var/lib/euiccbridge/locks"
DEFAULT_LOCK_TIMEOUT = 20.0
_POLL_INTERVAL = 0.2
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]")
_HELD_LOCKS = threading.local()


def _held_keys() -> set[str]:
    keys = getattr(_HELD_LOCKS, "keys", None)
    if keys is None:
        keys = set()
        _HELD_LOCKS.keys = keys
    return keys


def lock_key_for_config(config: "Config") -> Optional[str]:
    """Best available identifier for "which physical device is this
    operation touching" -- device_label if resolve_device_config() has
    already run, falling back to whichever of at_port/qmi_device is pinned.
    None means the device isn't known yet (e.g. the ambiguous "N devices
    found, none selected" case, which fails before any hardware access
    happens anyway) -- device_lock() treats that as "nothing to protect".
    """
    return config.device_label or config.at_port or config.qmi_device or None


def _lock_path(key: str) -> str:
    safe = _SAFE_NAME_RE.sub("_", key)
    return os.path.join(LOCK_DIR, f"{safe}.lock")


@contextlib.contextmanager
def device_lock(key: Optional[str], timeout: float = DEFAULT_LOCK_TIMEOUT):
    """Serialize access to one physical device across processes.

    Backed by flock(2): the kernel releases it automatically if the holding
    process dies (including SIGKILL), so a crashed process can't leave a
    permanent stale lock behind the way a hand-rolled "does this file
    exist" lock would. Raises SafetyError instead of hanging forever if the
    device is still busy after `timeout` seconds -- callers get a clear
    "try again" error rather than an indefinite wait.

    key=None (device not yet identified) is a no-op: nothing to protect
    yet, and every real caller that reaches this point with a known key has
    already resolved a specific device.
    """
    if not key:
        yield
        return
    held = _held_keys()
    if key in held:
        # Core transactions call lower-level operations that also use this
        # context manager. Re-entering in the same thread must not open a
        # second fd and deadlock against our own flock; other processes and
        # threads still contend normally.
        yield
        return
    os.makedirs(LOCK_DIR, exist_ok=True)
    path = _lock_path(key)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise SafetyError(f"device '{key}' is busy (locked by another euiccbridge process); try again")
                time.sleep(_POLL_INTERVAL)
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
