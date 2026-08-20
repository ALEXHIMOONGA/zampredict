"""Background analysis jobs.

When a user imports data the platform immediately retrains and rescores in a
worker thread. That work takes tens of seconds, which is far too long to hold
a request open, so progress is written here and the browser polls it. The row
is also the audit trail for what the analytics run actually did.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, JobStatus, PublicIdMixin, utcnow


class AnalysisJob(BaseModel, PublicIdMixin):
    """A single end-to-end analytics run for one business."""

    __tablename__ = "analysis_jobs"
    __serialize__ = (
        "id", "public_id", "status", "current_step", "steps_done",
        "steps_total", "message", "progress", "created_at", "finished_at",
    )
    __table_args__ = (
        Index("ix_analysis_job_business_created", "business_id", "created_at"),
        Index("ix_analysis_job_status", "status", "created_at"),
    )

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    triggered_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    dataset_id: Mapped[int | None] = mapped_column(
        ForeignKey("datasets.id", ondelete="SET NULL"), index=True
    )

    status: Mapped[str] = mapped_column(
        String(20), default=JobStatus.QUEUED.value, nullable=False, index=True
    )
    trigger: Mapped[str] = mapped_column(String(40), default="manual", nullable=False)

    current_step: Mapped[str | None] = mapped_column(String(80))
    steps_done: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    steps_total: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    message: Mapped[str | None] = mapped_column(Text())

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[float | None] = mapped_column(Float)

    # Per-step outcome: [{"step": "revenue forecast", "state": "ok",
    #                     "detail": "...", "seconds": 4.2}, ...]
    step_results: Mapped[list | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text())

    business = relationship("Business")
    triggered_by = relationship("User")
    dataset = relationship("Dataset")

    @property
    def status_enum(self) -> JobStatus:
        return JobStatus.coerce(self.status, JobStatus.QUEUED)

    @property
    def is_running(self) -> bool:
        return self.status in {JobStatus.QUEUED.value, JobStatus.RUNNING.value}

    @property
    def progress(self) -> int:
        """Completion percentage, clamped so a running job never shows 100."""
        if self.status_enum.is_terminal:
            return 100
        if not self.steps_total:
            return 0
        return min(96, int(round(self.steps_done / self.steps_total * 100)))

    @property
    def succeeded_steps(self) -> list[dict]:
        return [s for s in (self.step_results or []) if s.get("state") == "ok"]

    @property
    def skipped_steps(self) -> list[dict]:
        return [s for s in (self.step_results or []) if s.get("state") == "skipped"]

    @property
    def failed_steps(self) -> list[dict]:
        return [s for s in (self.step_results or []) if s.get("state") == "failed"]

    @property
    def age_seconds(self) -> float:
        return (utcnow() - self.created_at).total_seconds()

    def __repr__(self) -> str:  # pragma: no cover
        return f"<AnalysisJob business={self.business_id} {self.status}>"
