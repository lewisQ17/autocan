"""Background jobs (scans): progress, Dutch step text, log, cancel. Progress is pushed to the UI via `on_update`."""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import logging
import time
import uuid
from typing import Awaitable, Callable

from ..core.model import AdapterError, Busy
from .errors import NotFound

log = logging.getLogger("autocan.session.jobs")

KEEP_JOBS = 20
EMIT_EVERY = 0.1        # s; progress updates are throttled to this rate (state changes are always sent)
LOG_MAX = 300


class Job:
    def __init__(self, kind: str, runner: "JobRunner"):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.state = "running"
        self.progress = 0.0
        self.step = "Starten…"
        self.log: list[str] = []
        self.error: str | None = None
        self.result: object = None       # optional job outcome (correlate, battery test)
        self.started = time.time()
        self.finished: float | None = None
        self.task: asyncio.Task | None = None
        self._runner = runner
        self._last_emit = 0.0

    def to_json(self) -> dict:
        return {"id": self.id, "kind": self.kind, "state": self.state, "progress": round(self.progress, 3),
                "step": self.step, "log": list(self.log), "error": self.error, "result": self.result,
                "started": self.started,
                "finished": self.finished}

    def update(self, progress: float | None = None, step: str | None = None, logline: str | None = None) -> None:
        if progress is not None:
            self.progress = max(self.progress, max(0.0, min(1.0, float(progress))))
        if step:
            self.step = step
        if logline:
            self.log.append(logline)
            if len(self.log) > LOG_MAX:
                del self.log[: len(self.log) - LOG_MAX]
        now = time.monotonic()
        if logline or now - self._last_emit >= EMIT_EVERY:
            self._last_emit = now
            self._runner.emit(self)

    def note(self, line: str) -> None:
        self.update(logline=line)


class JobRunner:
    def __init__(self, on_update: Callable[[Job], None]):
        self._on_update = on_update
        self._jobs: dict[str, Job] = {}

    def emit(self, job: Job) -> None:
        try:
            self._on_update(job)
        except Exception:  # noqa: BLE001 - a broken listener must not break the job
            log.exception("job-update versturen faalde")

    def running(self) -> list[Job]:
        return [j for j in self._jobs.values() if j.state == "running"]

    def all(self) -> list[Job]:
        return list(self._jobs.values())

    def get(self, job_id: str) -> Job:
        j = self._jobs.get(job_id)
        if j is None:
            raise NotFound(_t("Deze taak bestaat niet (meer)."))
        return j

    def start(self, kind: str, fn: Callable[[Job], Awaitable[None]], exclusive: bool = True) -> Job:
        if exclusive and self.running():
            raise Busy(_t("Er loopt al een scan. Wacht tot die klaar is of annuleer hem."))
        job = Job(kind, self)
        self._jobs[job.id] = job
        self._trim()
        job.task = asyncio.create_task(self._run(job, fn), name=f"job-{kind}-{job.id}")
        job.task.add_done_callback(lambda _t, j=job: self._finalize(j))
        self.emit(job)
        return job

    def _finalize(self, job: Job) -> None:
        """A task cancelled before its first step never enters _run's handlers: close the job here."""
        if job.state == "running":
            job.state = "cancelled"
            job.step = "Geannuleerd"
            job.finished = time.time()
            self.emit(job)

    async def _run(self, job: Job, fn: Callable[[Job], Awaitable[None]]) -> None:
        try:
            await fn(job)
            job.state = "done"
            job.progress = 1.0
            job.step = "Klaar"
        except asyncio.CancelledError:
            job.state = "cancelled"
            job.step = "Geannuleerd"
            # do not re-raise: the job task is the outermost task; cancellation is its normal end
        except AdapterError as e:
            job.state = "error"
            job.error = str(e) or "De taak is mislukt."
            job.step = "Mislukt"
            log.warning("%s mislukt: %s", job.kind, job.error)
        except Exception as e:  # noqa: BLE001 - unexpected bug: log with traceback, show a Dutch error
            job.state = "error"
            job.error = f"Interne fout in AutoCAN ({type(e).__name__}). Bekijk het logboek."
            job.step = "Mislukt"
            log.exception("%s crashte", job.kind)
        finally:
            job.finished = time.time()
            self.emit(job)

    async def cancel(self, job_id: str) -> Job:
        job = self.get(job_id)
        if job.state == "running" and job.task is not None and not job.task.done():
            job.task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(job.task), 5.0)
            except asyncio.TimeoutError:
                log.warning("taak %s stopt niet binnen 5 s", job.id)
            except asyncio.CancelledError:
                if not job.task.done():
                    raise
        return job

    async def cancel_all(self) -> None:
        for j in self.running():
            await self.cancel(j.id)

    def _trim(self) -> None:
        done = [j for j in self._jobs.values() if j.state != "running"]
        while len(self._jobs) > KEEP_JOBS and done:
            old = done.pop(0)
            self._jobs.pop(old.id, None)
