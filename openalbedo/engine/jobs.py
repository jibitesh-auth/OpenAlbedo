"""
Lightweight Async Background Job Queue for Planetary-Scale Simulations.

Allows FastAPI endpoints to enqueue large citywide 24-hour CRIMS / counterfactual
batches without blocking HTTP worker threads or requiring external Celery/Redis.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional


@dataclass
class ScaleJobRecord:
    job_id: str
    job_type: str
    status: str  # "pending" | "running" | "completed" | "failed"
    created_at_unix: float
    completed_at_unix: Optional[float] = None
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "job_type": self.job_type,
            "status": self.status,
            "created_at_unix": self.created_at_unix,
            "completed_at_unix": self.completed_at_unix,
            "result": self.result,
            "error": self.error,
        }


class ScaleJobQueue:
    """ThreadPool-backed async job queue with bounded history retention."""

    def __init__(self, max_workers: int = 2, max_history: int = 512) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max(1, int(max_workers)), thread_name_prefix="openalbedo-job")
        self._max_history = max(32, int(max_history))
        self._lock = threading.Lock()
        self._jobs: OrderedDict[str, ScaleJobRecord] = OrderedDict()

    def submit(self, job_type: str, fn: Callable[[], Dict[str, Any]]) -> ScaleJobRecord:
        job_id = f"job-{uuid.uuid4().hex[:12]}"
        rec = ScaleJobRecord(
            job_id=job_id,
            job_type=job_type,
            status="pending",
            created_at_unix=time.time(),
        )
        with self._lock:
            self._jobs[job_id] = rec
            while len(self._jobs) > self._max_history:
                self._jobs.popitem(last=False)

        def _runner() -> None:
            with self._lock:
                rec.status = "running"
            try:
                out = fn()
                with self._lock:
                    rec.result = out
                    rec.status = "completed"
                    rec.completed_at_unix = time.time()
            except Exception as exc:
                with self._lock:
                    rec.error = str(exc)
                    rec.status = "failed"
                    rec.completed_at_unix = time.time()

        self._executor.submit(_runner)
        return rec

    def get(self, job_id: str) -> Optional[ScaleJobRecord]:
        with self._lock:
            return self._jobs.get(job_id)


_JOB_QUEUE: Optional[ScaleJobQueue] = None


def get_scale_job_queue() -> ScaleJobQueue:
    global _JOB_QUEUE
    if _JOB_QUEUE is None:
        _JOB_QUEUE = ScaleJobQueue()
    return _JOB_QUEUE
