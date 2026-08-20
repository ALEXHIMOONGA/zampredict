"""Flask CLI commands: database setup, seeding, analytics batch jobs."""

from __future__ import annotations

import time

import click
from flask import Flask
from flask.cli import with_appcontext

from app.extensions import db


def register_commands(app: Flask) -> None:
    app.cli.add_command(init_db)
    app.cli.add_command(seed_reference)
    app.cli.add_command(seed_demo)
    app.cli.add_command(create_admin)
    app.cli.add_command(bootstrap)
    app.cli.add_command(run_analytics)
    app.cli.add_command(reset_db)
    app.cli.add_command(doctor)
    app.cli.add_command(mail_test)


@click.command("init-db")
@with_appcontext
def init_db() -> None:
    """Create every table defined by the models."""
    db.create_all()
    click.secho(f"✓ {len(db.metadata.tables)} tables ready.", fg="green")


@click.command("reset-db")
@click.option("--yes", is_flag=True, help="Skip the confirmation prompt.")
@with_appcontext
def reset_db(yes: bool) -> None:
    """Drop and recreate every table. Destroys all data."""
    if not yes:
        click.confirm("This deletes ALL data. Continue?", abort=True)
    db.drop_all()
    db.create_all()
    click.secho("✓ Database reset.", fg="yellow")


@click.command("seed-reference")
@click.option("--replace-factors", is_flag=True, help="Delete and re-import seasonal factors.")
@with_appcontext
def seed_reference(replace_factors: bool) -> None:
    """Seed roles, permissions, sectors, regions and the seasonal factor catalogue."""
    from app.seeds import seed_all

    summary = seed_all(replace_factors=replace_factors)
    for key, value in summary.items():
        click.echo(f"  {key.replace('_', ' ').title():<28} {value}")
    click.secho("✓ Reference data seeded.", fg="green")


@click.command("seed-demo")
@click.option("--analytics/--no-analytics", default=True, help="Run forecasting and scoring afterwards.")
@with_appcontext
def seed_demo(analytics: bool) -> None:
    """Optional: create sample accounts with invented trading history.

    Nothing in ZamPredict needs this. It exists for demonstrations and for
    exercising the analytics stack without waiting to accumulate real records.
    """
    from app.seeds import DemoDataGenerator

    started = time.perf_counter()
    click.echo("Generating demonstration businesses and trading history…")
    summary = DemoDataGenerator().generate()
    click.secho(
        f"✓ {summary['businesses']} businesses for {summary['users']} users "
        f"in {time.perf_counter() - started:.1f}s",
        fg="green",
    )
    click.echo(f"  Shared password: {summary['password']}")
    for account in summary["accounts"]:
        flag = " (admin)" if account["admin"] else ""
        click.echo(f"  · {account['email']}{flag}")
    if analytics:
        _run_analytics_for_all()


@click.command("create-admin")
@click.option("--email", prompt=True)
@click.option("--name", prompt="Full name")
@click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
@with_appcontext
def create_admin(email: str, name: str, password: str) -> None:
    """Create (or promote) an administrator account."""
    from app.models import RoleName, User
    from app.repositories import RoleRepository, UserRepository

    users = UserRepository()
    roles = RoleRepository()
    admin_role = roles.by_name(RoleName.ADMIN.value)
    owner_role = roles.by_name(RoleName.OWNER.value)
    if admin_role is None:
        click.secho("Run 'flask seed-reference' first so roles exist.", fg="red")
        raise SystemExit(1)

    user = users.by_email(email)
    if user is None:
        user = User(email=email.strip().lower(), full_name=name, email_verified=True)
        user.set_password(password)
        db.session.add(user)
    else:
        user.set_password(password)
    existing_roles = {r.name for r in user.roles}
    for role in (admin_role, owner_role):
        if role and role.name not in existing_roles:
            user.roles.append(role)
    db.session.commit()
    click.secho(f"✓ Administrator ready: {user.email}", fg="green")


@click.command("bootstrap")
@click.option(
    "--demo/--no-demo",
    default=False,
    help="Also create sample businesses with invented trading history (off by default).",
)
@with_appcontext
def bootstrap(demo: bool) -> None:
    """One-shot setup: tables and reference data, ready for your own account.

    Demonstration data is deliberately *not* created. A new installation starts
    empty so the first numbers you see are your own.
    """
    from app.seeds import seed_all

    db.create_all()
    click.secho(f"✓ {len(db.metadata.tables)} tables ready.", fg="green")
    seed_all()
    click.secho("✓ Reference data seeded (sectors, provinces, seasonal factors, roles).", fg="green")

    if demo:
        from app.seeds import DemoDataGenerator

        summary = DemoDataGenerator().generate()
        click.secho(f"✓ {summary['businesses']} sample businesses created.", fg="yellow")
        click.echo(f"  Sign in with any listed email and the password {summary['password']}")
        _run_analytics_for_all()

    click.secho("\nZamPredict is ready.", fg="cyan", bold=True)
    click.echo("\nNext steps:")
    click.echo("  1. Start the server        python run.py")
    click.echo("  2. Open                    http://localhost:5000")
    click.echo("  3. Create your account     click “Create an account” and sign up")
    click.echo("  4. Add your business       the sign-up wizard asks for it straight after")
    click.echo("  5. Bring in your sales     Data → Import a CSV or Excel file, or type records in")
    click.echo(
        "\nThe analysis runs by itself as soon as an import finishes — there is\n"
        "nothing else to start. To force a fresh run later, use the Refresh\n"
        "insights button on the dashboard or  flask run-analytics."
    )


@click.command("run-analytics")
@click.option("--business-id", type=int, default=None, help="Limit to a single business.")
@with_appcontext
def run_analytics(business_id: int | None) -> None:
    """Train models, generate forecasts, score viability and refresh alerts."""
    _run_analytics_for_all(business_id)


def _run_analytics_for_all(business_id: int | None = None) -> None:
    from app.models import Business
    from app.services.alerts import AlertEngine
    from app.services.forecasting import ForecastEngine
    from app.services.ml import AnomalyDetector, DemandModel, ViabilityModel
    from app.services.scoring import ViabilityService
    from app.utils.errors import ZamPredictError

    businesses = (
        [db.session.get(Business, business_id)]
        if business_id
        else db.session.query(Business).all()
    )
    businesses = [b for b in businesses if b is not None]
    if not businesses:
        click.secho("No businesses found.", fg="yellow")
        return

    forecaster = ForecastEngine()
    demand = DemandModel()
    detector = AnomalyDetector()
    survival = ViabilityModel()
    scorer = ViabilityService()
    alerts = AlertEngine()

    for business in businesses:
        click.echo(f"\n▸ {business.display_name}")
        for label, action in (
            ("demand model", lambda b=business: demand.train(b)),
            ("anomaly scan", lambda b=business: detector.scan(b)),
            ("survival model", lambda b=business: survival.train(b)),
            ("revenue forecast", lambda b=business: forecaster.generate(b, target="revenue")),
            ("viability assessment", lambda b=business: scorer.assess(b)),
            ("alerts", lambda b=business: alerts.evaluate(b)),
        ):
            started = time.perf_counter()
            try:
                action()
                click.secho(
                    f"    ✓ {label:<22} {time.perf_counter() - started:5.1f}s", fg="green"
                )
            except ZamPredictError as exc:
                click.secho(f"    – {label:<22} skipped: {exc.message}", fg="yellow")
            except Exception as exc:  # pragma: no cover
                db.session.rollback()
                click.secho(f"    ✗ {label:<22} failed: {exc}", fg="red")
    click.secho("\n✓ Analytics run complete.", fg="green", bold=True)


@click.command("doctor")
@with_appcontext
def doctor() -> None:
    """Report on the runtime environment and platform readiness."""
    from sqlalchemy import text

    from app.repositories import PlatformRepository
    from app.services.forecasting import kernel_availability
    from app.services.ml import ModelRegistry

    click.secho("ZamPredict environment check", bold=True)
    try:
        version = db.session.execute(text("select version()")).scalar_one()
        click.secho(f"  ✓ Database  {version.split(',')[0]}", fg="green")
    except Exception as exc:
        click.secho(f"  ✗ Database  {exc}", fg="red")
        # The email check needs no database, and a person whose database is
        # down still deserves to know whether their mail settings are right.
        _report_email_configuration()
        return

    tables = db.session.execute(
        text("select count(*) from information_schema.tables where table_schema='public'")
    ).scalar_one()
    click.echo(f"  · Tables    {tables}")

    kernels = kernel_availability()
    tone = "green" if kernels["prophet_installed"] else "yellow"
    click.secho(
        f"  {'✓' if kernels['prophet_installed'] else '!'} Prophet   "
        f"{'installed' if kernels['prophet_installed'] else 'not installed (statistical kernel will be used)'}",
        fg=tone,
    )

    usage = ModelRegistry().disk_usage()
    click.echo(f"  · Models    {usage['artefacts']} artefact(s), {usage['bytes'] / 1024:.0f} KB")

    counters = PlatformRepository().platform_counters()
    for key, value in counters.items():
        click.echo(f"  · {key.replace('_', ' ').title():<18} {value}")

    _report_email_configuration()


_DIAGNOSIS_TONES = {"ready": ("✓", "green"), "suppressed": ("!", "yellow"), "incomplete": ("!", "yellow")}


def _report_email_configuration() -> None:
    """Print the outbound-email section shared by `doctor` and `mail-test`."""
    from app.services.notifications import Mailer

    diagnosis = Mailer().diagnose()
    mark, tone = _DIAGNOSIS_TONES.get(diagnosis.status, ("!", "yellow"))
    click.secho(f"  {mark} Email     {diagnosis.summary()}", fg=tone)
    for key, value in diagnosis.settings().items():
        click.echo(f"      {key:<22} {value}")
    for warning in diagnosis.warnings:
        click.secho(f"      ! {warning}", fg="yellow")
    if not diagnosis.ok or diagnosis.warnings:
        click.secho(f"      → {diagnosis.next_action}", fg="cyan")
        click.echo("      → Step-by-step guide: docs/EMAIL_SETUP.md")


@click.command("mail-test")
@click.option("--to", "recipient", required=True, help="Address to send the test message to.")
@with_appcontext
def mail_test(recipient: str) -> None:
    """Diagnose the MAIL_* settings and send one real test message."""
    from app.services.notifications import MailOutcome, Mailer

    mailer = Mailer()
    diagnosis = mailer.diagnose()

    click.secho("ZamPredict email check", bold=True)
    click.echo("")
    for line in diagnosis.as_lines():
        click.echo(f"  {line}")
    click.echo("")

    if diagnosis.missing:
        click.secho(
            "✗ Nothing was sent: the configuration is incomplete. Fill in the values above in "
            ".env, then run this command again.",
            fg="red",
        )
        raise SystemExit(1)

    if diagnosis.suppress_send:
        # A person who typed `mail-test` wants a real answer, so the send goes
        # ahead regardless — but they must know ordinary app mail is still off.
        click.secho(
            "! MAIL_SUPPRESS_SEND is true. This test still contacts the server so you get a real "
            "answer, but password reset emails from the running app are NOT being delivered. "
            "Set MAIL_SUPPRESS_SEND=false in .env once this test passes.",
            fg="yellow",
        )
        click.echo("")

    click.echo(f"Sending a test message to {recipient} …")
    attempt = mailer.send_test(recipient)

    if attempt.outcome is MailOutcome.SENT:
        click.secho(f"✓ Delivered to {recipient}.", fg="green", bold=True)
        click.echo("  Check the inbox — and the spam folder, which is where first messages land.")
        if diagnosis.suppress_send:
            click.secho(
                "  Remaining step: set MAIL_SUPPRESS_SEND=false in .env and restart the server.",
                fg="yellow",
            )
        return

    click.secho(f"✗ Delivery failed: {attempt.error}", fg="red", bold=True)
    if attempt.cause:
        click.echo("")
        click.secho("  Likely cause", bold=True)
        for chunk in click.wrap_text(attempt.cause, width=76).splitlines():
            click.echo(f"  {chunk}")
    click.echo("")
    click.echo("  Full guide: docs/EMAIL_SETUP.md")
    raise SystemExit(1)
