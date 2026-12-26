from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class JobStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    PAUSED_LOGIN = "PAUSED_LOGIN"
    PAUSED_CONFIG_ERROR = "PAUSED_CONFIG_ERROR"
    PAUSED_UNCERTAIN = "PAUSED_UNCERTAIN"
    PAUSED_AMBIGUOUS = "PAUSED_AMBIGUOUS"
    WAITING_AI_RECHECK = "WAITING_AI_RECHECK"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class StageStatus(str, Enum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    PAUSED = "paused"
    WARNING = "warning"
    ERROR = "error"


class StageEvent(BaseModel):
    stage: str
    status: StageStatus
    timestamp: str = Field(default_factory=utc_now_iso)
    message: str
    recovery_action: Optional[str] = None


class JobInput(BaseModel):
    file_path: str
    first_name: str
    last_name: str
    submission_title: str
    output_folder: str
    cdp_url: Optional[str] = None
    turnitin_url: Optional[str] = None


class SimilarityResult(BaseModel):
    display_value: Optional[str] = None
    status_label: Optional[str] = None
    pdf_path: Optional[str] = None
    checked_at: Optional[str] = None


class AIWritingResult(BaseModel):
    display_value: Optional[str] = None
    status_label: Optional[str] = None
    pdf_path: Optional[str] = None
    last_checked_at: Optional[str] = None
    recheck_at: Optional[str] = None
    recheck_count: int = 0


class JobRecord(BaseModel):
    job_id: str
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    status: JobStatus = JobStatus.PENDING
    current_stage: str = "queued"
    inputs: JobInput

    # Submission tracking & idempotency
    confirm_attempted: bool = False
    submission_id: Optional[str] = None
    confirmation_timestamp: Optional[str] = None

    # Results
    similarity: SimilarityResult = Field(default_factory=SimilarityResult)
    ai_writing: AIWritingResult = Field(default_factory=AIWritingResult)
    summary: Optional[str] = None

    # Error / Recovery
    error_message: Optional[str] = None
    recovery_action: Optional[str] = None

    # Timeline
    stages: list[StageEvent] = Field(default_factory=list)
