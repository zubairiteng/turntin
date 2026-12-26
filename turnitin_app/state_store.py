from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Dict, Optional

from .config import STATE_FILE
from .models import JobRecord, JobStatus, StageEvent, StageStatus, utc_now_iso


class StateStore:
    """Thread-safe, atomic JSON persistence for jobs and pending AI rechecks."""

    def __init__(self, state_file: Optional[Path] = None) -> None:
        self._path = Path(state_file) if state_file else STATE_FILE
        self._lock = threading.RLock()
        self._jobs: Dict[str, JobRecord] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self._path.exists():
                self._jobs = {}
                return
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                jobs_data = raw.get("jobs", {})
                self._jobs = {
                    jid: JobRecord.model_validate(jdata)
                    for jid, jdata in jobs_data.items()
                }
            except Exception:
                # Preserve corrupt file as backup rather than crashing
                backup = self._path.with_suffix(".corrupt.bak")
                try:
                    self._path.replace(backup)
                except OSError:
                    pass
                self._jobs = {}

    def _save(self) -> None:
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "updated_at": utc_now_iso(),
                "jobs": {
                    jid: job.model_dump(mode="json")
                    for jid, job in self._jobs.items()
                },
            }
            tmp_path = self._path.with_suffix(".tmp")
            tmp_path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp_path, self._path)

    def list_jobs(self) -> list[JobRecord]:
        with self._lock:
            return sorted(
                (job.model_copy(deep=True) for job in self._jobs.values()),
                key=lambda j: j.created_at,
                reverse=True,
            )

    def get_job(self, job_id: str) -> Optional[JobRecord]:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.model_copy(deep=True) if job else None

    def upsert_job(self, job: JobRecord) -> JobRecord:
        with self._lock:
            job.updated_at = utc_now_iso()
            self._jobs[job.job_id] = job.model_copy(deep=True)
            self._save()
            return job.model_copy(deep=True)

    def append_stage(
        self,
        job_id: str,
        stage: str,
        status: StageStatus,
        message: str,
        recovery_action: Optional[str] = None,
    ) -> Optional[JobRecord]:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            event = StageEvent(
                stage=stage,
                status=status,
                message=message,
                recovery_action=recovery_action,
            )
            job.stages.append(event)
            job.current_stage = stage
            job.updated_at = utc_now_iso()
            self._save()
            return job.model_copy(deep=True)

    def get_pending_rechecks(self) -> list[JobRecord]:
        with self._lock:
            return [
                job.model_copy(deep=True)
                for job in self._jobs.values()
                if job.status == JobStatus.WAITING_AI_RECHECK and job.submission_id
            ]
