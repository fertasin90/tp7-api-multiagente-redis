"""Contratos públicos de la API y del registro persistido en Redis."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


JobStatus = Literal["PENDING", "RUNNING", "WAITING_APPROVAL", "SUCCEEDED", "INCOMPLETE", "REJECTED", "FAILED"]
TERMINAL = {"SUCCEEDED", "INCOMPLETE", "REJECTED", "FAILED"}


def utcnow():
    return datetime.now(timezone.utc).isoformat()


class TaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000)
    mode: Literal["offline", "openai"] = "offline"
    operation: Literal["compare", "reserve"] = "compare"
    batch_id: str = Field(default="manual", pattern=r"^[a-zA-Z0-9_.-]{1,80}$")


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    approved: bool
    comment: str = Field(default="", max_length=500)


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str
    status: JobStatus
    request: TaskRequest
    created_at: str = Field(default_factory=utcnow)
    updated_at: str = Field(default_factory=utcnow)
    started_at: str | None = None
    finished_at: str | None = None
    phase: Literal["start", "resume"] = "start"
    approval: dict | None = None
    interrupt: dict | None = None
    result: dict | None = None
    error: str | None = None
    trace_id: str | None = None
    queue_ms: float | None = None
    execution_ms: float | None = None
    usage: list[dict] = Field(default_factory=list)
