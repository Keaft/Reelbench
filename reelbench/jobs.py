"""Background jobs (encodes, remuxes) run one at a time with progress + log."""

import itertools
import queue
import threading
import time
import traceback


class Job:
    _ids = itertools.count(1)

    def __init__(self, title, fn):
        self.id = next(self._ids)
        self.title = title
        self.fn = fn
        self.status = "queued"      # queued | running | done | failed | cancelled
        self.progress = None        # 0..1 or None (unknown)
        self.stage = ""
        self.lines = []
        self.created = time.time()
        self.finished = None
        self.result = None
        self.cancel_event = threading.Event()

    def log(self, msg):
        for line in str(msg).splitlines() or [""]:
            self.lines.append(line)
        del self.lines[:-500]

    def set(self, progress=None, stage=None):
        if progress is not None:
            self.progress = max(0.0, min(1.0, progress))
        if stage is not None:
            self.stage = stage

    def to_dict(self, with_log=False):
        d = {"id": self.id, "title": self.title, "status": self.status, "progress": self.progress,
             "stage": self.stage, "created": self.created, "finished": self.finished,
             "result": self.result, "last": self.lines[-1] if self.lines else ""}
        if with_log:
            d["log"] = self.lines
        return d


class JobQueue:
    def __init__(self):
        self.jobs = {}
        self._q = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()

    def submit(self, title, fn):
        job = Job(title, fn)
        self.jobs[job.id] = job
        self._q.put(job)
        return job

    def cancel(self, job_id):
        job = self.jobs.get(job_id)
        if job and job.status in ("queued", "running"):
            job.cancel_event.set()
            if job.status == "queued":
                job.status = "cancelled"
        return job

    def list(self):
        return [j.to_dict() for j in sorted(self.jobs.values(), key=lambda j: -j.id)]

    def _worker(self):
        while True:
            job = self._q.get()
            if job.status == "cancelled":
                continue
            job.status = "running"
            try:
                job.result = job.fn(job)
                job.status = "cancelled" if job.cancel_event.is_set() else "done"
                if job.status == "done":
                    job.progress = 1.0
            except Exception as e:  # noqa: BLE001 - report anything to the UI
                if job.cancel_event.is_set():
                    job.status = "cancelled"
                    job.log("Cancelled.")
                else:
                    job.status = "failed"
                    job.log(f"ERROR: {e}")
                    job.log(traceback.format_exc())
            job.finished = time.time()
