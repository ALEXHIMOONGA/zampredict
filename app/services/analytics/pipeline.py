"""The analytics pipeline: the thing that turns raw records into insight.

Before this module existed, training and scoring only ever ran from the CLI.
A user could sign up, import two years of trading history, and land on a
dashboard where every predictive chart was empty — because nothing in the web
application had ever asked for a forecast. This is that missing link.

Design notes
------------
*Runs in a worker thread.* A full run is thirty seconds to two minutes. That
cannot happen inside a request, so :meth:`AnalyticsPipeline.run_async` pushes
its own application context in a daemon thread and the browser polls
``/analysis/status``.

*Progress is persisted, not in-memory.* :class:`AnalysisJob` rows survive a
reload, so a user who refreshes mid-run still sees the progress bar.

*Every step is independently fallible.* A business with 40 days of history
cannot train a survival model, but it can absolutely have a forecast. Steps
that cannot run are recorded as ``skipped`` with a plain-language reason
rather than collapsing the whole run.

*Tier-aware.* Free accounts run the steps their plan includes and skip the
rest, so we never burn CPU computing something the user cannot see.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable, Iterable

from flask import current_app, has_app_context

from app.extensions import db
from app.models import AnalysisJob, Business, JobStatus, SalesRecord, utcnow
from app.utils.errors import InsufficientDataError, ZamPredictError

# Minimum history before a step is even attempted. Below these thresholds the
# step is skipped with an explanation instead of failing noisily.
MIN_ROWS_FOR_FORECAST = 21
MIN_ROWS_FOR_ML = 60
MIN_ROWS_FOR_SURVIVAL = 90

# A job whose row has not been touched in this long has lost its worker —
# almost always a process restart. Measured from the last update rather than
# from creation, because every completed step writes to the row: that makes
# this a heartbeat, so a genuinely slow run on a large dataset is never killed
# while it is still making progress, and a dead one is noticed quickly instead
# of leaving the user watching a spinner for a quarter of an hour.
STALE_JOB_SECONDS = 180


@dataclass
class Step:
    """One unit of analytical work."""

    key: str
    label: str
    # Shown to the user while the step runs. Written in plain language.
    description: str
    action: Callable[[Business], object]
    min_rows: int = 0
    feature: str | None = None  # gated behind this entitlement, if any


class AnalyticsPipeline:
    """Trains, forecasts, scores and alerts for one business."""

    def __init__(self) -> None:
        self._services = None

    # -- service wiring ------------------------------------------------------

    def _load(self):
        """Import the heavy analytical stack lazily.

        scikit-learn, Prophet and pandas together cost several seconds of
        import time. Deferring them keeps `flask --help` and the test suite's
        collection phase fast.
        """
        if self._services is None:
            from app.services.alerts import AlertEngine
            from app.services.forecasting import ForecastEngine
            from app.services.ml import AnomalyDetector, DemandModel, ViabilityModel
            from app.services.scoring import ViabilityService

            self._services = {
                "forecaster": ForecastEngine(),
                "demand": DemandModel(),
                "detector": AnomalyDetector(),
                "survival": ViabilityModel(),
                "scorer": ViabilityService(),
                "alerts": AlertEngine(),
            }
        return self._services

    def steps(self, *, tier_features: frozenset[str] | None = None) -> list[Step]:
        """The ordered plan for a run, filtered by what the plan allows."""
        s = self._load()
        all_steps = [
            Step(
                "forecast",
                "Sales forecast",
                "Predicting your sales for the weeks ahead",
                lambda b: s["forecaster"].generate(b, target="revenue"),
                min_rows=MIN_ROWS_FOR_FORECAST,
            ),
            Step(
                "demand",
                "Demand model",
                "Learning what drives your busy and quiet days",
                lambda b: s["demand"].train(b),
                min_rows=MIN_ROWS_FOR_ML,
                feature="ml_models",
            ),
            Step(
                "anomalies",
                "Unusual days",
                "Looking for days that do not fit your normal pattern",
                lambda b: s["detector"].scan(b),
                min_rows=MIN_ROWS_FOR_ML,
                feature="ml_models",
            ),
            Step(
                "survival",
                "Survival model",
                "Comparing your trajectory with other businesses",
                lambda b: s["survival"].train(b),
                min_rows=MIN_ROWS_FOR_SURVIVAL,
                feature="ml_models",
            ),
            Step(
                "viability",
                "Business health score",
                "Working out your business health score",
                lambda b: s["scorer"].assess(b),
                min_rows=MIN_ROWS_FOR_FORECAST,
                feature="viability_scoring",
            ),
            Step(
                "alerts",
                "Alerts",
                "Checking for anything you should know about",
                lambda b: s["alerts"].evaluate(b),
            ),
        ]
        if tier_features is None:
            return all_steps
        return [st for st in all_steps if st.feature is None or st.feature in tier_features]

    # -- entry points --------------------------------------------------------

    def run(
        self,
        business: Business,
        *,
        job: AnalysisJob | None = None,
        triggered_by=None,
        trigger: str = "manual",
        dataset_id: int | None = None,
        tier_features: frozenset[str] | None = None,
    ) -> AnalysisJob:
        """Run the pipeline synchronously and return the completed job."""
        if job is None:
            job = self.create_job(
                business,
                triggered_by=triggered_by,
                trigger=trigger,
                dataset_id=dataset_id,
                tier_features=tier_features,
            )
        return self._execute(business.id, job.id, tier_features)

    def run_async(
        self,
        business: Business,
        *,
        triggered_by=None,
        trigger: str = "import",
        dataset_id: int | None = None,
        tier_features: frozenset[str] | None = None,
    ) -> AnalysisJob:
        """Queue a run in a worker thread and return the job immediately.

        The caller must have committed its own work first — the thread opens a
        fresh session and will not see uncommitted rows.
        """
        job = self.create_job(
            business,
            triggered_by=triggered_by,
            trigger=trigger,
            dataset_id=dataset_id,
            tier_features=tier_features,
        )

        app = current_app._get_current_object()
        business_id, job_id = business.id, job.id

        def _worker() -> None:
            with app.app_context():
                try:
                    AnalyticsPipeline()._execute(business_id, job_id, tier_features)
                except Exception:  # pragma: no cover - the thread must never die silently
                    app.logger.exception("Analytics job %s crashed", job_id)
                finally:
                    db.session.remove()

        thread = threading.Thread(
            target=_worker, name=f"zp-analytics-{job_id}", daemon=True
        )
        thread.start()
        return job

    # -- job bookkeeping -----------------------------------------------------

    def create_job(
        self,
        business: Business,
        *,
        triggered_by=None,
        trigger: str = "manual",
        dataset_id: int | None = None,
        tier_features: frozenset[str] | None = None,
    ) -> AnalysisJob:
        self.expire_stale_jobs(business.id)
        job = AnalysisJob(
            business_id=business.id,
            triggered_by_id=getattr(triggered_by, "id", None),
            dataset_id=dataset_id,
            trigger=trigger,
            status=JobStatus.QUEUED.value,
            steps_total=len(self.steps(tier_features=tier_features)),
            current_step="Getting ready",
            message="Preparing to analyse your data.",
            step_results=[],
        )
        db.session.add(job)
        db.session.commit()
        return job

    @staticmethod
    def expire_stale_jobs(business_id: int | None = None) -> int:
        """Fail jobs orphaned by a process restart so the UI stops spinning."""
        cutoff = utcnow() - timedelta(seconds=STALE_JOB_SECONDS)
        query = db.session.query(AnalysisJob).filter(
            AnalysisJob.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
            AnalysisJob.updated_at < cutoff,
        )
        if business_id is not None:
            query = query.filter(AnalysisJob.business_id == business_id)
        stale = query.all()
        for job in stale:
            job.status = JobStatus.FAILED.value
            job.error = "The analysis stopped unexpectedly. Please run it again."
            job.finished_at = utcnow()
        if stale:
            db.session.commit()
        return len(stale)

    @staticmethod
    def active_job(business_id: int) -> AnalysisJob | None:
        AnalyticsPipeline.expire_stale_jobs(business_id)
        return (
            db.session.query(AnalysisJob)
            .filter(
                AnalysisJob.business_id == business_id,
                AnalysisJob.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
            )
            .order_by(AnalysisJob.created_at.desc())
            .first()
        )

    @staticmethod
    def latest_job(business_id: int) -> AnalysisJob | None:
        return (
            db.session.query(AnalysisJob)
            .filter(AnalysisJob.business_id == business_id)
            .order_by(AnalysisJob.created_at.desc())
            .first()
        )

    # -- execution -----------------------------------------------------------

    def _execute(
        self, business_id: int, job_id: int, tier_features: frozenset[str] | None
    ) -> AnalysisJob:
        job = db.session.get(AnalysisJob, job_id)
        business = db.session.get(Business, business_id)
        if job is None or business is None:  # pragma: no cover
            raise ZamPredictError("The analysis job or business no longer exists.")

        steps = self.steps(tier_features=tier_features)
        row_count = self._row_count(business_id)

        job.status = JobStatus.RUNNING.value
        job.started_at = utcnow()
        job.steps_total = len(steps)
        job.current_step = steps[0].label if steps else None
        job.message = "Analysing your data…"
        db.session.commit()

        results: list[dict] = []
        started_all = time.perf_counter()

        for index, step in enumerate(steps):
            job.current_step = step.label
            job.message = step.description
            job.steps_done = index
            db.session.commit()

            started = time.perf_counter()

            if row_count < step.min_rows:
                results.append(
                    {
                        "step": step.key,
                        "label": step.label,
                        "state": "skipped",
                        "detail": (
                            f"Needs at least {step.min_rows} days of sales history — "
                            f"you have {row_count}. Add more records and run it again."
                        ),
                        "seconds": 0.0,
                    }
                )
                continue

            try:
                step.action(business)
                db.session.commit()
                results.append(
                    {
                        "step": step.key,
                        "label": step.label,
                        "state": "ok",
                        "detail": None,
                        "seconds": round(time.perf_counter() - started, 2),
                    }
                )
            except InsufficientDataError as exc:
                db.session.rollback()
                results.append(
                    {
                        "step": step.key,
                        "label": step.label,
                        "state": "skipped",
                        "detail": exc.message,
                        "seconds": round(time.perf_counter() - started, 2),
                    }
                )
            except ZamPredictError as exc:
                db.session.rollback()
                results.append(
                    {
                        "step": step.key,
                        "label": step.label,
                        "state": "skipped",
                        "detail": exc.message,
                        "seconds": round(time.perf_counter() - started, 2),
                    }
                )
            except Exception as exc:  # pragma: no cover - defensive
                db.session.rollback()
                self._log_exception(step, exc)
                results.append(
                    {
                        "step": step.key,
                        "label": step.label,
                        "state": "failed",
                        "detail": str(exc)[:400],
                        "seconds": round(time.perf_counter() - started, 2),
                    }
                )

            # Re-attach after any rollback above before the next iteration.
            job = db.session.get(AnalysisJob, job_id)
            business = db.session.get(Business, business_id)
            job.step_results = list(results)
            job.steps_done = index + 1
            db.session.commit()

        failed = [r for r in results if r["state"] == "failed"]
        succeeded = [r for r in results if r["state"] == "ok"]

        job = db.session.get(AnalysisJob, job_id)
        job.step_results = results
        job.steps_done = len(steps)
        job.finished_at = utcnow()
        job.duration_seconds = round(time.perf_counter() - started_all, 2)
        job.current_step = None

        if failed and not succeeded:
            job.status = JobStatus.FAILED.value
            job.message = "The analysis could not be completed."
            job.error = failed[0]["detail"]
        elif failed or len(succeeded) < len(steps):
            job.status = JobStatus.PARTIAL.value
            job.message = self._summarise(results)
        else:
            job.status = JobStatus.SUCCEEDED.value
            job.message = "Your analysis is ready."

        db.session.commit()
        return job

    # -- helpers -------------------------------------------------------------

    @staticmethod
    def _row_count(business_id: int) -> int:
        from sqlalchemy import func, select

        return (
            db.session.scalar(
                select(func.count(func.distinct(SalesRecord.transaction_date))).where(
                    SalesRecord.business_id == business_id
                )
            )
            or 0
        )

    @staticmethod
    def _summarise(results: Iterable[dict]) -> str:
        results = list(results)
        ok = sum(1 for r in results if r["state"] == "ok")
        skipped = [r for r in results if r["state"] == "skipped"]
        if not skipped:
            return "Your analysis is ready."
        if ok == 0:
            return skipped[0]["detail"] or "Not enough history to analyse yet."
        if len(skipped) == 1:
            return (
                "Your analysis is ready. One step needs more sales history "
                "before it can run."
            )
        return (
            f"Your analysis is ready. {len(skipped)} steps need more sales "
            "history before they can run."
        )

    @staticmethod
    def _log_exception(step: Step, exc: Exception) -> None:
        if has_app_context():
            current_app.logger.exception("Analytics step %s failed: %s", step.key, exc)


def run_analytics_for_all(business_id: int | None = None, echo=None) -> list[AnalysisJob]:
    """Run the pipeline across every business. Used by the CLI and scheduler."""
    pipeline = AnalyticsPipeline()
    query = db.session.query(Business)
    if business_id is not None:
        query = query.filter(Business.id == business_id)
    businesses = query.all()

    jobs = []
    for business in businesses:
        if echo:
            echo(business)
        jobs.append(pipeline.run(business, trigger="scheduled"))
    return jobs
