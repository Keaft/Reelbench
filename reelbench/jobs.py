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
        self.started = None
        self._last_tick = {}
        self.finished = None
        self.result = None
        self.cancel_event = threading.Event()

    def log(self, msg):
        stamp = time.strftime("%H:%M:%S")
        for line in str(msg).splitlines() or [""]:
            self.lines.append(f"{stamp}  {line}" if line.strip() else "")
        del self.lines[:-1500]

    def log_every(self, key, seconds, msg):
        """Log at most once per `seconds` for this key (progress chatter)."""
        now = time.time()
        if now - self._last_tick.get(key, 0) >= seconds:
            self._last_tick[key] = now
            self.log(msg)

    def set(self, progress=None, stage=None):
        if progress is not None:
            self.progress = max(0.0, min(1.0, progress))
        if stage is not None:
            self.stage = stage

    def to_dict(self, with_log=False):
        now = time.time()
        elapsed = ((self.finished or now) - self.started) if self.started else 0
        eta = None
        if self.status == "running" and self.progress and self.progress > 0.02 and elapsed > 5:
            eta = elapsed * (1 - self.progress) / self.progress
        d = {"id": self.id, "title": self.title, "status": self.status, "progress": self.progress,
             "stage": self.stage, "created": self.created, "finished": self.finished,
             "elapsed": elapsed, "eta": eta, "log_len": len(self.lines),
             "result": self.result, "last": (self.lines[-1] if self.lines else "")[10:] or ""}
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
            job.started = time.time()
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
