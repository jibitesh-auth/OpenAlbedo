"""Shared security controls: brute-force lockout for credential checks.

Failures are counted per key (an email address, or a client IP for admin keys). After
`MAX_FAILURES` failures inside `WINDOW_S` the key is locked for `LOCK_S`. Locks apply
whether or not an account exists, so a lockout never reveals which emails are registered.

State is in-process. A deployment with several API workers should front them with one
shared limiter (for example Redis) or a gateway; the in-process lock still caps each worker.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from typing import Deque, Dict, Optional

from fastapi import HTTPException, status

MAX_FAILURES = int(os.environ.get("OPENALBEDO_LOCKOUT_MAX_FAILURES", "5"))
WINDOW_S = float(os.environ.get("OPENALBEDO_LOCKOUT_WINDOW_S", "900"))
LOCK_S = float(os.environ.get("OPENALBEDO_LOCKOUT_SECONDS", "900"))
_MAX_KEYS = 50_000

_lock = threading.Lock()
_failures: Dict[str, Deque[float]] = {}
_locked_until: Dict[str, float] = {}


def _norm(key: str) -> str:
    return (key or "").strip().lower()[:200]


def retry_after(key: str) -> Optional[int]:
    """Seconds until `key` is unlocked, or None when it is not locked."""
    k = _norm(key)
    now = time.monotonic()
    with _lock:
        until = _locked_until.get(k)
        if until is None:
            return None
        if until <= now:
            _locked_until.pop(k, None)
            return None
        return max(1, int(until - now))


def ensure_not_locked(*keys: str) -> None:
    for key in keys:
        wait = retry_after(key)
        if wait is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed attempts. Please wait and try again.",
                headers={"Retry-After": str(wait)},
            )


def record_failure(*keys: str) -> None:
    now = time.monotonic()
    with _lock:
        if len(_failures) > _MAX_KEYS:
            for k in [k for k, q in _failures.items() if not q or now - q[-1] > WINDOW_S]:
                _failures.pop(k, None)
            for k in [k for k, u in _locked_until.items() if u <= now]:
                _locked_until.pop(k, None)
        for key in keys:
            k = _norm(key)
            q = _failures.setdefault(k, deque())
            while q and now - q[0] > WINDOW_S:
                q.popleft()
            q.append(now)
            if len(q) >= MAX_FAILURES:
                _locked_until[k] = now + LOCK_S
                q.clear()


def record_success(*keys: str) -> None:
    with _lock:
        for key in keys:
            k = _norm(key)
            _failures.pop(k, None)
            _locked_until.pop(k, None)


def reset_all() -> None:
    """Test helper."""
    with _lock:
        _failures.clear()
        _locked_until.clear()
