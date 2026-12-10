from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


EntryStatus = Literal["running", "paused", "completed"]
PeriodType = Literal["today", "week", "month", "all"]


class LoginRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=256)


class AuthStatusOut(BaseModel):
    auth_required: bool
    authenticated: bool


class ProjectOut(BaseModel):
    id: int
    slug: str
    name: str
    color: str


class TimeEntryOut(BaseModel):
    id: int
    project_id: int
    project_slug: str
    project_name: str
    project_color: str
    description: str
    started_at: str
    ended_at: str | None
    last_resumed_at: str | None
    accumulated_seconds: int
    duration_seconds: int
    elapsed_seconds: int
    status: EntryStatus


class StartTimerRequest(BaseModel):
    project: str = Field(..., min_length=1, max_length=64)
    description: str = Field(default="", max_length=5000)
    stop_active: bool = False


class StopTimerRequest(BaseModel):
    description: str | None = Field(default=None, max_length=5000)


class UpdateEntryRequest(BaseModel):
    project: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=5000)
    duration_seconds: int | None = Field(default=None, ge=0, le=86400 * 7)


class ManualEntryRequest(BaseModel):
    project: str = Field(..., min_length=1, max_length=64)
    duration_minutes: float = Field(..., gt=0, le=24 * 60)
    description: str = Field(default="", max_length=5000)
    ended_at: datetime | None = None


class ProjectSummaryOut(BaseModel):
    id: int
    slug: str
    name: str
    color: str
    total_seconds: int
    session_count: int
    percentage: float


class SummaryOut(BaseModel):
    period: PeriodType
    total_seconds: int
    session_count: int
    projects: list[ProjectSummaryOut]
    active_entry: TimeEntryOut | None


class NoteOut(BaseModel):
    date: str
    content: str
    updated_at: str | None


class NoteUpdateRequest(BaseModel):
    content: str = Field(default="", max_length=20000)
