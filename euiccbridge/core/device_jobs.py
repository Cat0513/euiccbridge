"""Per-device job serialization (P3).

Root-cause fix for concurrent hardware access (problem class A):

* **Cross-process**: existing ``device_lock`` (flock) remains the authority so
  the entrypoint SMS loops, CLI, and Web API cannot open AT/QMI at once.
* **In-process**: a fair per-device gate so concurrent Web/API threads line
  up instead of all contending on flock and racing timeouts.

Public hardware operations should call ``run_device_job`` at their outer
boundary (or rely on ``device_lock`` alone for single-threaded CLI). Nested
calls inside an already-running job must not re-enter ``run_device_job`` on
the same device with a non-reentrant wait -- use unlocked helpers under an
outer job, or rely on ``device_lock`` re-entrancy for flock only.

Background SMS uses ``skip_if_busy=True`` so an interactive eSIM/CFUN job
never waits behind (or blocks on) a sync tick.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional, TypeVar

from .device_lock import DEFAULT_LOCK_TIMEOUT, device_lock, lock_key_for_config
from .security import SafetyError

T = TypeVar("T")

# Per-device in-process fair gates (not reentrant -- outer job only).
_GATES: dict[str, threading.Lock] = {}
_GATES_MU = threading.Lock()
# Thread-local: which device keys this thread already holds via run_device_job
# (re-entrant no-op for nested public calls on the same thread).
_HELD = threading.local()


def _held() -> set[str]:
    keys = getattr(_HELD, "keys", None)
    if keys is None:
        keys = set()
        _HELD.keys = keys
    return keys


def _gate(key: str) -> threading.Lock:
    with _GATES_MU:
        lock = _GATES.get(key)
        if lock is None:
            lock = threading.Lock()
            _GATES[key] = lock
        return lock


def run_device_job(
    key: Optional[str],
    fn: Callable[[], T],
    *,
    job_name: str = "job",
    timeout: float = DEFAULT_LOCK_TIMEOUT,
    skip_if_busy: bool = False,
    use_flock: bool = True,
    flock_timeout: Optional[float] = None,
) -> T:
    """Run ``fn`` exclusively for one physical device.

    Parameters
    ----------
    key:
        Device label / lock key (from ``lock_key_for_config``). ``None`` runs
        ``fn`` immediately with no serialization.
    skip_if_busy:
        If the in-process gate or flock is held, return a skip dict instead of
        waiting (background SMS). Interactive paths leave this False.
    use_flock:
        Also take the cross-process flock inside the job (default True).
    flock_timeout:
        Flock wait; defaults to ``timeout``. Ignored when ``skip_if_busy``.
    """
    if not key:
        return fn()

    held = _held()
    if key in held:
        # Nested job on the same thread -- do not re-acquire the fair gate.
        if use_flock:
            with device_lock(key, timeout=flock_timeout if flock_timeout is not None else timeout):
                return fn()
        return fn()

    gate = _gate(key)
    if skip_if_busy:
        if not gate.acquire(blocking=False):
            return {  # type: ignore[return-value]
                "ok": True,
                "skipped": True,
                "reason": "device_busy",
                "retryable": True,
                "job": job_name,
            }
    else:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SafetyError(
                    f"device '{key}' is busy (job '{job_name}' wait timed out); try again"
                )
            if gate.acquire(blocking=True, timeout=min(remaining, 0.2)):
                break

    held.add(key)
    try:
        if not use_flock:
            return fn()
        ft = 0.0 if skip_if_busy else (flock_timeout if flock_timeout is not None else timeout)
        try:
            with device_lock(key, timeout=ft):
                return fn()
        except SafetyError:
            if skip_if_busy:
                return {  # type: ignore[return-value]
                    "ok": True,
                    "skipped": True,
                    "reason": "device_busy",
                    "retryable": True,
                    "job": job_name,
                }
            raise
    finally:
        held.discard(key)
        gate.release()


def run_for_config(
    config,
    fn: Callable[[], T],
    *,
    job_name: str = "job",
    timeout: float = DEFAULT_LOCK_TIMEOUT,
    skip_if_busy: bool = False,
    flock_timeout: Optional[float] = None,
) -> T:
    """Convenience: derive the lock key from a Config and run the job."""
    return run_device_job(
        lock_key_for_config(config),
        fn,
        job_name=job_name,
        timeout=timeout,
        skip_if_busy=skip_if_busy,
        flock_timeout=flock_timeout,
    )
