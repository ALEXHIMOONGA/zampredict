"""The analytics pipeline and its automatic trigger after import.

These tests exist because of a real regression: for a while the pipeline only
ever ran from the CLI, so a user could import two years of trading history and
land on a dashboard where every predictive chart was empty. The assertion that
importing produces a job is the one that must never be deleted.
"""

from __future__ import annotations

import io
from datetime import date, timedelta

import pytest

from app.models import AnalysisJob, Forecast, JobStatus, ViabilityAssessment
from app.services.analytics import AnalyticsPipeline


def _csv_bytes(days: int = 120, start: date | None = None) -> bytes:
    """A CSV in the exact shape the download template produces."""
    start = start or date.today() - timedelta(days=days)
    header = (
        "Date,Product / service,Quantity,Unit price,Revenue,"
        "Cost of goods,Discount,Customers,Channel,Notes\n"
    )
    rows = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        revenue = 2400 + offset * 6 + (700 if day.weekday() in (4, 5) else 0)
        rows.append(
            f"{day.isoformat()},Mealie meal,{revenue / 120:.2f},120.00,"
            f"{revenue:.2f},{revenue * 0.68:.2f},0,{int(revenue / 220)},in_store,"
        )
    return (header + "\n".join(rows)).encode()


# ---------------------------------------------------------------------------
# The pipeline itself
# ---------------------------------------------------------------------------


def test_a_run_produces_a_forecast_and_a_score(app, db, business):
    job = AnalyticsPipeline().run(business, trigger="test")

    assert job.status in (JobStatus.SUCCEEDED.value, JobStatus.PARTIAL.value)
    assert job.finished_at is not None
    assert job.progress == 100

    forecast = (
        db.session.query(Forecast).filter(Forecast.business_id == business.id).first()
    )
    assessment = (
        db.session.query(ViabilityAssessment)
        .filter(ViabilityAssessment.business_id == business.id)
        .first()
    )

    assert forecast is not None, "the run produced no forecast"
    assert len(forecast.points) > 0, "the forecast has no points to plot"
    assert assessment is not None, "the run produced no health score"


def test_every_step_is_recorded_with_its_outcome(app, db, business):
    job = AnalyticsPipeline().run(business, trigger="test")

    assert job.step_results, "no per-step record was kept"
    keys = {step["step"] for step in job.step_results}
    assert {"forecast", "viability", "alerts"} <= keys

    for step in job.step_results:
        assert step["state"] in {"ok", "skipped", "failed"}
        # A skipped step is only acceptable if it explains itself.
        if step["state"] != "ok":
            assert step["detail"], f"{step['step']} gave no reason"


def test_a_thin_history_skips_rather_than_fails(app, db, owner):
    """A business with a fortnight of records cannot train a survival model,
    but it must still get everything it *can* have."""
    from app.models import SalesRecord, utcnow
    from app.repositories import ReferenceRepository
    from app.services.business_service import BusinessService

    reference = ReferenceRepository()
    business = BusinessService().create(
        owner,
        name="Thin History Traders",
        sector_id=reference.sector_by_code("retail").id,
        region_id=reference.region_by_code("lusaka").id,
        employee_count=1,
        monthly_operating_cost=3000,
        opening_cash_balance=5000,
        founded_on=utcnow() - timedelta(days=40),
    )
    db.session.commit()

    now = utcnow()
    db.session.bulk_insert_mappings(
        SalesRecord,
        [
            {
                "business_id": business.id,
                "transaction_date": date.today() - timedelta(days=offset),
                "quantity": 10,
                "unit_price": 50.0,
                "revenue": 500.0,
                "cost_of_goods": 320.0,
                "discount": 0.0,
                "customer_count": 5,
                "channel": "in_store",
                "source": "seed",
                "row_hash": f"thin-{business.id}-{offset}",
                "created_at": now,
                "updated_at": now,
            }
            for offset in range(14)
        ],
    )
    db.session.commit()

    job = AnalyticsPipeline().run(business, trigger="test")

    # Not a failure: a partial answer is the correct answer here.
    assert job.status != JobStatus.FAILED.value
    skipped = {step["step"] for step in job.step_results if step["state"] == "skipped"}
    assert "survival" in skipped


def test_a_free_plan_run_skips_the_paid_steps(app, db, business):
    """We do not burn CPU computing things the user is not allowed to see."""
    from app.services.billing import FREE_PLAN

    steps = AnalyticsPipeline().steps(tier_features=FREE_PLAN.features)
    keys = {step.key for step in steps}

    assert "forecast" in keys and "alerts" in keys
    assert "demand" not in keys
    assert "viability" not in keys


def test_a_stale_job_is_failed_rather_than_left_spinning(app, db, business):
    """A process restart mid-run would otherwise leave the UI polling for ever."""
    from app.models import utcnow
    from app.services.analytics.pipeline import STALE_JOB_SECONDS

    stale_moment = utcnow() - timedelta(seconds=STALE_JOB_SECONDS + 60)
    job = AnalysisJob(
        business_id=business.id,
        status=JobStatus.RUNNING.value,
        created_at=stale_moment,
    )
    db.session.add(job)
    db.session.commit()

    # Staleness is a heartbeat: the row has not been touched since this
    # moment, which is what distinguishes a dead worker from a slow one.
    db.session.query(AnalysisJob).filter(AnalysisJob.id == job.id).update(
        {"updated_at": stale_moment}, synchronize_session=False
    )
    db.session.commit()

    AnalyticsPipeline.expire_stale_jobs(business.id)
    db.session.refresh(job)

    assert job.status == JobStatus.FAILED.value
    assert job.error


# ---------------------------------------------------------------------------
# The trigger — the actual bug this all exists to prevent
# ---------------------------------------------------------------------------


def test_importing_a_file_queues_an_analysis(auth_client, app, db, business):
    before = db.session.query(AnalysisJob).count()

    response = auth_client.post(
        "/data/import",
        data={"schema": "sales", "file": (io.BytesIO(_csv_bytes()), "sales.csv")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )

    assert response.status_code == 200
    after = db.session.query(AnalysisJob).count()
    assert after > before, (
        "importing data did not queue an analysis — this is the bug where "
        "uploading a file left every chart empty"
    )


def test_the_status_endpoint_reports_progress(auth_client, app, db, business):
    job = AnalyticsPipeline().run(business, trigger="test")

    # Poll the specific job rather than "whatever is active" — another test
    # may legitimately have a background run in flight, and this assertion is
    # about the run we just made.
    payload = auth_client.get(f"/analysis/status/{job.public_id}").get_json()

    assert payload["state"] in {"succeeded", "partial", "failed"}
    assert payload["progress"] == 100
    assert payload["running"] is False
    assert payload["finished"] is True
    assert isinstance(payload["results"], list)


def test_the_bare_status_endpoint_answers_for_the_active_business(
    auth_client, app, db, business
):
    """The shape both interfaces poll. Keys must stay stable."""
    AnalyticsPipeline().run(business, trigger="test")

    payload = auth_client.get("/analysis/status").get_json()

    assert set(payload) >= {
        "state", "running", "progress", "step", "message",
        "steps_done", "steps_total", "results", "finished",
    }


def test_a_run_can_be_started_from_the_web(auth_client, app, db, business):
    response = auth_client.post(
        "/analysis/run",
        headers={"X-Requested-With": "XMLHttpRequest"},
        data={"trigger": "manual"},
    )

    assert response.status_code in (200, 202)
    assert response.get_json()["public_id"]


def test_one_user_cannot_poll_another_users_job(auth_client, app, db, business, owner):
    """Job identifiers are opaque, but the ownership check is what enforces it."""
    from app.models import RoleName, User
    from app.repositories import RoleRepository
    from app.services.business_service import BusinessService
    from app.repositories import ReferenceRepository
    from app.models import utcnow

    intruder = User(email="intruder@test.zm", full_name="Intruder", email_verified=True)
    intruder.set_password("TestPassword123")
    role = RoleRepository().by_name(RoleName.OWNER.value)
    if role:
        intruder.roles.append(role)
    db.session.add(intruder)
    db.session.commit()

    reference = ReferenceRepository()
    other = BusinessService().create(
        intruder,
        name="Intruder Trading",
        sector_id=reference.sector_by_code("retail").id,
        region_id=reference.region_by_code("lusaka").id,
        employee_count=1,
        monthly_operating_cost=1000,
        opening_cash_balance=1000,
        founded_on=utcnow() - timedelta(days=100),
    )
    db.session.commit()

    victim_job = AnalysisJob(business_id=other.id, status=JobStatus.SUCCEEDED.value)
    db.session.add(victim_job)
    db.session.commit()

    response = auth_client.get(f"/analysis/status/{victim_job.public_id}")
    assert response.status_code == 404


def test_a_slow_but_live_job_is_left_alone(app, db, business):
    """The heartbeat must not kill a long run that is still making progress."""
    from datetime import timedelta

    from app.models import utcnow
    from app.services.analytics.pipeline import STALE_JOB_SECONDS

    job = AnalysisJob(
        business_id=business.id,
        status=JobStatus.RUNNING.value,
        created_at=utcnow() - timedelta(seconds=STALE_JOB_SECONDS * 4),
    )
    db.session.add(job)
    db.session.commit()  # updated_at is now, i.e. the worker just reported in

    AnalyticsPipeline.expire_stale_jobs(business.id)
    db.session.refresh(job)

    assert job.status == JobStatus.RUNNING.value
