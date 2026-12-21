"""Background job queue.

Jobs are persisted in the `jobs` table and executed by a pool of worker threads, so a server restart does not lose
work (queued/running jobs are re-queued on start-up). The class is deliberately small: to scale across machines
replace `enqueue`/`_worker` with Redis + RQ/Celery/BullMQ - the pipeline (`run_pipeline(doc_id)`) stays unchanged.
"""
from __future__ import annotations

import queue
import threading

from sqlalchemy import func, select

from app.config import settings
from app.db import session_scope
from app.models import Job, utcnow
from app.services.pipeline import run_pipeline


class JobQueue:
    def __init__(self) -> None:
        self._q: queue.Queue[int] = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()

    @property
    def started(self) -> bool:
        return bool(self._threads)

    def start(self, workers: int | None = None) -> None:
        with self._lock:
            if self._threads:
                return
            for i in range(workers or settings.WORKERS):
                t = threading.Thread(target=self._worker, name=f"doc-worker-{i}", daemon=True)
                t.start()
                self._threads.append(t)
        self.recover()

    def recover(self) -> int:
        """Re-queue jobs interrupted by a restart."""
        with session_scope() as s:
            ids = list(s.scalars(select(Job.id).where(Job.status.in_(("queued", "running")))))
            for jid in ids:
                job = s.get(Job, jid)
                job.status = "queued"
        for jid in ids:
            self._q.put(jid)
        return len(ids)

    def enqueue(self, doc_id: str) -> int:
        with session_scope() as s:
            job = Job(document_id=doc_id, status="queued")
            s.add(job)
            s.flush()
            jid = job.id
        self._q.put(jid)
        return jid

    def _worker(self) -> None:
        while True:
            jid = self._q.get()
            try:
                with session_scope() as s:
                    job = s.get(Job, jid)
                    if job is None or job.status == "done":
                        continue
                    job.status, job.attempts, job.started_at = "running", job.attempts + 1, utcnow()
                    doc_id = job.document_id
                ok = run_pipeline(doc_id)
                with session_scope() as s:
                    job = s.get(Job, jid)
                    if job:
                        job.status, job.finished_at = ("done" if ok else "failed"), utcnow()
            except Exception as e:  # keep the worker alive no matter what
                try:
                    with session_scope() as s:
                        job = s.get(Job, jid)
                        if job:
                            job.status, job.error, job.finished_at = "failed", str(e)[:500], utcnow()
                except Exception:
                    pass
            finally:
                self._q.task_done()

    def join(self) -> None:
        """Block until every queued job is finished (used by tests / evaluation)."""
        self._q.join()

    def stats(self) -> dict:
        with session_scope() as s:
            rows = dict(s.execute(select(Job.status, func.count()).group_by(Job.status)).all())
        return {"workers": len(self._threads), "queued": rows.get("queued", 0), "running": rows.get("running", 0),
                "done": rows.get("done", 0), "failed": rows.get("failed", 0)}


job_queue = JobQueue()
