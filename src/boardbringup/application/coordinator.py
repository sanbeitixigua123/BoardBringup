from __future__ import annotations

import os
import queue
import tempfile
import threading
import time
import uuid
from typing import BinaryIO
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from .contracts import ApplicationError, JobEvent, JobSnapshot, JobStatus

JobResult = dict[str, object] | tuple[JobStatus, dict[str, object] | None] | None


class JobContext:
    def __init__(self, coordinator: ExecutionCoordinator, job_id: str, cancelled: threading.Event) -> None:
        self._coordinator = coordinator
        self.job_id = job_id
        self._cancelled = cancelled

    def emit(self, stage: str, message: str) -> None:
        self._coordinator._emit(self.job_id, stage, message)

    def set_status(self, status: JobStatus) -> None:
        self._coordinator._set_status(self.job_id, status)

    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()


class ExecutionCoordinator:
    def __init__(self, max_queue: int = 16, *, lock_path: Path | None = None,
                 lock_timeout_s: float = 30.0) -> None:
        if max_queue < 1 or lock_timeout_s < 0:
            raise ValueError("max_queue must be positive and lock_timeout_s non-negative")
        self._queue: queue.Queue[tuple[str, Callable[[JobContext], JobResult], bool]] = queue.Queue(maxsize=max_queue)
        self._lock_path = lock_path or Path(tempfile.gettempdir()) / ".boardbringup-eda-v1.lock"
        self._lock_timeout_s = lock_timeout_s
        self._mutex = threading.RLock()
        self._jobs: dict[str, JobSnapshot] = {}
        self._cancel: dict[str, threading.Event] = {}
        self._idempotency: dict[str, tuple[str, tuple[str, str]]] = {}
        self._pending_status: dict[str, JobStatus] = {}
        self._stopping = False
        self._worker = threading.Thread(target=self._work, name="boardbringup-serial-worker", daemon=True)
        self._worker.start()

    def find_idempotent_job(self, kind: str, idempotency_key: str | None,
                            request_fingerprint: str | None = None) -> JobSnapshot | None:
        with self._mutex:
            if self._stopping:
                raise ApplicationError("JOB_BUSY", "Coordinator is shutting down", retryable=True)
            if idempotency_key is None:
                return None
            existing = self._idempotency.get(idempotency_key)
            if existing is None:
                return None
            job_id, scope = existing
            if scope != (kind, request_fingerprint or ""):
                raise ApplicationError("INVALID_REQUEST", "Idempotency key already used for a different request")
            return self._jobs[job_id]

    def submit(self, kind: str, fn: Callable[[JobContext], JobResult], *,
               idempotency_key: str | None = None, request_fingerprint: str | None = None,
               requires_eda: bool = True) -> JobSnapshot:
        with self._mutex:
            if self._stopping:
                raise ApplicationError("JOB_BUSY", "Coordinator is shutting down", retryable=True)
            scope_key = (kind, request_fingerprint or "")
            if idempotency_key is not None and idempotency_key in self._idempotency:
                existing_job_id, existing_scope = self._idempotency[idempotency_key]
                if existing_scope != scope_key:
                    raise ApplicationError("INVALID_REQUEST", "Idempotency key already used for a different request")
                return self._jobs[existing_job_id]
            job_id = "job-" + uuid.uuid4().hex
            cancelled = threading.Event()
            snap = JobSnapshot(job_id=job_id, kind=kind, status="queued")
            self._jobs[job_id] = snap
            self._cancel[job_id] = cancelled
            if idempotency_key is not None:
                self._idempotency[idempotency_key] = (job_id, scope_key)
            try:
                self._queue.put_nowait((job_id, fn, requires_eda))
            except queue.Full as error:
                del self._jobs[job_id]
                del self._cancel[job_id]
                if idempotency_key is not None:
                    del self._idempotency[idempotency_key]
                raise ApplicationError("JOB_BUSY", "Execution queue is full", retryable=True) from error
            return snap

    def _emit(self, job_id: str, stage: str, message: str) -> None:
        with self._mutex:
            snap = self._jobs[job_id]
            event = JobEvent(seq=len(snap.events) + 1, stage=stage, message=message,
                             timestamp_utc=datetime.now(timezone.utc).isoformat())
            self._jobs[job_id] = snap.model_copy(update={"events": (*snap.events, event)})

    def _set_status(self, job_id: str, status: JobStatus) -> None:
        with self._mutex:
            if status in ("delivered", "reuse_only", "refused"):
                # Legacy callbacks can announce a terminal status before returning their result.
                self._pending_status[job_id] = status
                return
            self._jobs[job_id] = self._jobs[job_id].model_copy(update={"status": status})

    def _finish(self, job_id: str, status: JobStatus, result: dict[str, object] | None) -> None:
        with self._mutex:
            self._pending_status.pop(job_id, None)
            self._jobs[job_id] = self._jobs[job_id].model_copy(update={"status": status, "result": result})

    def _acquire_eda_lock(self) -> BinaryIO:
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        stream = self._lock_path.open("a+b")
        try:
            deadline = time.monotonic() + self._lock_timeout_s
            if os.name == "nt":
                import msvcrt

                while True:
                    try:
                        stream.seek(0)
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                        return stream
                    except OSError as error:
                        if time.monotonic() >= deadline:
                            raise ApplicationError(
                                "JOB_BUSY",
                                "Timed out waiting for EDA process lock",
                                retryable=True,
                            ) from error
                        time.sleep(0.05)
            else:
                import fcntl

                while True:
                    try:
                        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        return stream
                    except OSError as error:
                        if time.monotonic() >= deadline:
                            raise ApplicationError(
                                "JOB_BUSY",
                                "Timed out waiting for EDA process lock",
                                retryable=True,
                            ) from error
                        time.sleep(0.05)
        except BaseException:
            stream.close()
            raise

    @staticmethod
    def _release_eda_lock(stream: BinaryIO) -> None:
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        finally:
            stream.close()

    def _drop_idempotency_locked(self, job_id: str) -> None:
        for key, value in tuple(self._idempotency.items()):
            if value[0] == job_id:
                del self._idempotency[key]

    def _drop_idempotency(self, job_id: str) -> None:
        with self._mutex:
            self._drop_idempotency_locked(job_id)

    def _work(self) -> None:
        while True:
            try:
                job_id, fn, requires_eda = self._queue.get(timeout=0.1)
            except queue.Empty:
                with self._mutex:
                    if self._stopping and self._queue.empty():
                        return
                continue
            try:
                context = JobContext(self, job_id, self._cancel[job_id])
                if context.is_cancelled():
                    self._set_status(job_id, "cancelled")
                    self._drop_idempotency(job_id)
                    continue
                self._set_status(job_id, "running")
                context.emit("running", "Job started")
                lock_handle: BinaryIO | None = None
                try:
                    if requires_eda:
                        lock_handle = self._acquire_eda_lock()
                    returned = fn(context)
                    requested_status: JobStatus | None = None
                    if isinstance(returned, tuple):
                        requested_status, result = returned
                    else:
                        result = returned
                    with self._mutex:
                        current = self._jobs[job_id]
                        if current.status == "cancelled" or requested_status == "cancelled":
                            self._finish(job_id, "cancelled", result)
                            self._drop_idempotency(job_id)
                        else:
                            if context.is_cancelled() and current.status != "cancelled":
                                event = JobEvent(
                                    seq=len(current.events) + 1, stage="cancellation",
                                    message="Cancellation arrived after the operation entered its non-interruptible commit stage; retaining the delivered result",
                                    timestamp_utc=datetime.now(timezone.utc).isoformat(),
                                )
                                current = current.model_copy(update={"events": (*current.events, event)})
                            final_status = requested_status or self._pending_status.get(job_id, "completed")
                            self._jobs[job_id] = current
                            self._finish(job_id, final_status, result)
                finally:
                    if lock_handle is not None:
                        self._release_eda_lock(lock_handle)
            except ApplicationError as error:
                with self._mutex:
                    self._pending_status.pop(job_id, None)
                    self._jobs[job_id] = self._jobs[job_id].model_copy(update={
                        "status": "failed", "error": str(error), "error_code": error.code,
                        "result": error.result,
                    })
                    self._drop_idempotency(job_id)
            except Exception as error:
                with self._mutex:
                    self._pending_status.pop(job_id, None)
                    self._jobs[job_id] = self._jobs[job_id].model_copy(update={"status": "failed", "error": f"{type(error).__name__}: {error}"})
                    self._drop_idempotency_locked(job_id)
            except BaseException as error:
                with self._mutex:
                    self._pending_status.pop(job_id, None)
                    self._jobs[job_id] = self._jobs[job_id].model_copy(update={"status": "failed", "error": f"{type(error).__name__}: {error}"})
                    self._drop_idempotency_locked(job_id)
                raise
            finally:
                self._queue.task_done()

    def get_job(self, job_id: str, *, after_seq: int = 0) -> JobSnapshot:
        with self._mutex:
            snap = self._jobs.get(job_id)
        if snap is None:
            raise ApplicationError("JOB_NOT_FOUND", f"Unknown job: {job_id}")
        return snap.model_copy(update={"events": tuple(event for event in snap.events if event.seq > after_seq)})

    def cancel(self, job_id: str) -> JobSnapshot:
        with self._mutex:
            snap = self._jobs.get(job_id)
            if snap is None:
                raise ApplicationError("JOB_NOT_FOUND", f"Unknown job: {job_id}")
            if snap.status == "queued":
                self._cancel[job_id].set()
                snap = snap.model_copy(update={"status": "cancelled"})
                self._drop_idempotency_locked(job_id)
            elif snap.status in ("running", "verifying", "cancelling"):
                self._cancel[job_id].set()
                snap = snap.model_copy(update={"status": "cancelling"})
            self._jobs[job_id] = snap
            return snap

    def shutdown(self, timeout: float | None = None) -> None:
        with self._mutex:
            self._stopping = True
        self._worker.join(timeout=timeout)
