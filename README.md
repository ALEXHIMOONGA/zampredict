# ZamPredict

**Predictive analytics for Zambian small and medium enterprises.**

ZamPredict turns an SME's own transactional records into localised seasonal demand
forecasts, an explainable business-viability score, prioritised operational alerts,
what-if scenario planning, peer benchmarking and board-ready reporting.

The differentiator is localisation. Off-the-shelf forecasting tools ship with a
Western holiday calendar and have never heard of Kuomboka, Ncwala, Likumbi Lya Mize,
the harvest marketing window or the November planting squeeze — all of which move
Zambian SME demand by 20–115%. ZamPredict carries a curated catalogue of 29 such
events, each with a demand multiplier, a confidence level, ramp-up/ramp-down
behaviour, a province and an optional sector, and feeds them into the forecasting
kernel as first-class regressors.

---

## Contents

- [Quick start](#quick-start)
- [The two interfaces](#the-two-interfaces)
- [Plans and pricing](#plans-and-pricing)
- [What is in the box](#what-is-in-the-box)
- [Architecture](#architecture)
- [The analytical stack](#the-analytical-stack)
- [Project layout](#project-layout)
- [Configuration](#configuration)
- [Command-line interface](#command-line-interface)
- [REST API](#rest-api)
- [Testing](#testing)
- [Deployment](#deployment)
- [Documentation](#documentation)

---

## Quick start

### Requirements

| Component  | Version | Notes                                                        |
|------------|---------|--------------------------------------------------------------|
| Python     | 3.10–3.12 | Verified on 3.10, 3.11 and 3.12. **Not** 3.13+ — psycopg2 and prophet have no wheels for it yet |
| PostgreSQL | 14+     | Required — the schema uses JSONB, partial indexes and window functions |
| RAM        | 2 GB+   | Model training is the peak consumer                           |

### Option A — Docker (nothing else to install)

```bash
cp .env.example .env          # edit SECRET_KEY before any real use
docker compose up --build
docker compose exec web flask bootstrap
```

Open <http://localhost:5000>.

### Option B — Local

```bash
# 1. Create the database
createdb zampredict
createuser zampredict --pwprompt

# 2. Install
python -m venv .venv
source .venv/bin/activate           # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 3. Configure
cp .env.example .env                # set DATABASE_URL and SECRET_KEY

# 4. Create tables and reference data
flask bootstrap

# 5. Run
python run.py
```

### First run

`flask bootstrap` creates the schema and the reference data — sectors,
provinces, roles and the 29 Zambian seasonal factors — and stops there. It takes
a few seconds and creates no accounts and no business records, so the first
figures you see are your own.

From <http://localhost:5000>:

1. **Sign up.** Choose "Create an account" and register with your own email
   address and a password.
2. **Add your business.** The wizard that follows asks for the sector, province,
   employee count and monthly operating cost. Those answers drive the seasonal
   model and the viability rubric, so answer them honestly.
3. **Bring in your sales.** Go to **Data → Import** and upload a CSV or Excel
   file — the importer infers the column layout and shows you a preview before
   anything is written. If you have no file, **Data → Add record** takes typed
   entries one day at a time.
4. **Nothing.** The analysis starts by itself the moment an import finishes.
   A progress bar follows it — twenty seconds to a minute, depending on how
   much history you gave it — and the dashboard, forecast, health score and
   alerts are populated when it lands. There is a **Refresh insights** button
   on the dashboard to run it again by hand, and `flask run-analytics` does the
   same from the command line.

   How much history you need: under 21 days gives you records and totals; 21
   days unlocks the forecast and the health score; 60 unlocks the demand model
   and unusual-day detection; 90 unlocks the survival model. Steps that cannot
   run yet say so in plain language rather than failing silently.

If you want a populated instance for a demonstration or for exercising the
analytics stack, `flask bootstrap --demo` adds sample businesses with invented
trading history. Nothing in the product depends on it.

### The two interfaces

ZamPredict has two front ends over the same database — the same records, the
same forecasts, the same account, and no duplicated logic between them.

The **full console** at `/dashboard` is the analyst's surface: twelve headline
measures, the whole chart set, the simulator, benchmarking and reporting.

**ZamPredict Simple** at `/simple` is built for owners who are not comfortable
with technology, which describes a large share of the Zambian SME market. One
question per screen, large touch targets, mobile-first, and no jargon at all —
it says *"You sold K38,307 in the last 7 days. That is K2,668 less than the 7
days before"* rather than rendering a metric tile. Every string a user reads
there passes through `app/simple/language.py`, so the vocabulary lives in one
testable place; a test fails the build if a word like "viability" or "anomaly"
reaches that interface. Users move between the two from the account menu.

### Plans and pricing

Every new account starts with **14 days of Pro, fully unlocked** — no card, no
phone number. After that it settles onto the free plan.

| | Free | Pro |
|---|---|---|
| Businesses | 1 | Unlimited |
| Importing | CSV, 1,000 rows per file | CSV and Excel, any size |
| Headline measures | 4 core figures | All 12 |
| Charts | Sales trend, monthly performance | Every chart |
| History analysed | Last 90 days | Everything |
| **Records kept** | **Forever** | **Forever** |
| Forecast | 30 days, no confidence range | Up to 365 days, with range |
| Business health score | — | Yes, fully explained |
| Machine-learning models | — | Yes |
| What-if simulator | — | Yes |
| Sector benchmarking and seasonality | — | Yes |
| Alerts | 3 most urgent | All, plus email |
| PDF and Excel reports | — | Yes |
| REST API and full export | — | Yes |

Pro is **K150 a month or K1,500 a year** (two months free). The free tier caps
what is *analysed*, never what is *stored*: an SME that stops paying keeps every
record it has ever entered, and upgrading reveals the full history again
immediately. Deleting a shop owner's books to force an upgrade is not a lever
this product pulls.

Enforcement is server-side throughout — `require_feature` decorators, `gate`
blueprint guards, quantitative clamps and a check inside the importer — so a
hand-crafted request is refused exactly like a click. Where a paid feature would
have appeared, the interface renders a locked panel that says what the feature
is and links to the pricing page. It never shows a blurred or invented chart.

### Payments

Upgrades are paid by mobile money through PawaPay: **MTN, Airtel and Zamtel**.
With `PAWAPAY_API_TOKEN` empty — the default — the client runs its own
simulator, so the entire checkout including the PIN wait, success and failure
works offline with no account. Going live is an `.env` change and nothing else.
See `docs/PAYMENTS.md` if present, and the PawaPay block in `.env.example`.

### Email

Password resets and verification need SMTP. Gmail requires a 16-character App
Password, which only becomes available once 2-Step Verification is on — using
the account password is the single most common cause of "the email never
arrives". Run `flask mail-test --to you@example.com` for a full diagnosis and a
real send attempt; `docs/EMAIL_SETUP.md` is the step-by-step guide. In
development the reset link is also shown on screen, so you can never lock
yourself out of your own instance.

### Verify the installation

```bash
flask doctor
```

Reports on the database connection, table count, whether Prophet initialised, model
registry usage and platform counters.

---

## What is in the box

### Forecasting
Prophet with the Zambian seasonal catalogue injected as a custom holiday frame,
plus multiplicative seasonality and additional Fourier terms sized to the available
history. If Prophet is unavailable or fails to initialise, an **STL + Holt-Winters +
ridge-regression ensemble** takes over automatically — a genuine decomposed
forecast with empirical prediction intervals, not a placeholder. Accuracy is
measured by rolling-origin cross-validation on held-out periods and reported on
weekly buckets (the unit an SME actually plans in), with the daily figure retained
alongside it.

### Viability scoring
Six weighted dimensions — financial stability, growth, operational execution,
market position, management discipline and risk resilience — built from 26
documented indicators. Each indicator maps a real metric onto 0–100 through an
explicit piecewise scale and writes out its own reasoning in plain language.
Ceilings prevent a strong dimension from masking a fatal one: a business that has
run out of cash cannot score above the at-risk band no matter how disciplined its
record-keeping is.

### Machine learning
- **Random Forest demand model** over 30+ engineered calendar, lag, rolling and
  event-intensity features, with recursive multi-step inference and per-feature
  importances surfaced as prediction explanations.
- **Calibrated Random Forest survival classifier** trained on rolling 180-day
  windows labelled by the *realised* 90-day outcome. Labels come from the data, not
  from an assumption, and features are computed strictly from information available
  at the cut-off, so there is no look-ahead leakage.
- **Isolation Forest anomaly detection**, confirmed against a robust residual
  z-score so every flagged day carries an interpretable "expected vs actual".

### Alerting
Fourteen rules across cash flow, sales, inventory, viability, risk, market position,
seasonality and data quality. Each alert carries a severity, a priority, an
explanation of how the number was calculated and a specific recommended action.
Alerts de-duplicate by fingerprint and auto-resolve when the condition clears.

### What-if simulation
Fourteen levers — revenue, expenses, pricing with elasticity, cost inflation,
demand, seasonal amplification, kwacha depreciation with import exposure, headcount
with wage cost, marketing spend with response rate, and inventory investment.
Scenarios run through the same metric pipeline that produces the live figures, and
the simulator warns when assumptions are implausible or cash goes negative.

### Reporting
Executive PDF with embedded charts rendered from the identical Plotly specification
used on screen, multi-sheet Excel workbooks with a native chart, and CSV extracts.
Every report closes with a methodology and data-provenance appendix.

---

## Architecture

Four layers, strictly separated. Dependencies point downwards only.

```
┌──────────────────────────────────────────────────────────────────────┐
│  PRESENTATION        Jinja templates · REST API v1 · design system    │
│                      app/web/ · app/api/ · app/templates/ · static/   │
├──────────────────────────────────────────────────────────────────────┤
│  APPLICATION         Forecasting · Scoring · ML · Ingestion · Alerts  │
│  SERVICES            Simulation · Analytics · Reporting · Charts      │
│                      app/services/                                    │
├──────────────────────────────────────────────────────────────────────┤
│  DOMAIN              Repositories (the only code that queries)        │
│                      SQLAlchemy models · 29 normalised tables         │
│                      app/repositories/ · app/models/                  │
├──────────────────────────────────────────────────────────────────────┤
│  INFRASTRUCTURE      PostgreSQL 14+ · Alembic · model registry ·      │
│                      SMTP · rate limiting · audit trail               │
└──────────────────────────────────────────────────────────────────────┘
```

Rules the codebase holds to:

- Blueprints call services. Services call repositories. Repositories call the
  database. No layer reaches past the one below it.
- `db.session` appears only in the repository layer and in service transaction
  boundaries — never in a template or a view.
- Services raise typed domain errors (`InsufficientDataError`, `IngestionError`,
  `AuthorizationError`, …). The presentation layer translates those into HTTP.
  Nothing below the presentation layer imports `abort`.
- The web UI and the REST API consume the same services, so a figure can never
  disagree between the two.

A full TOGAF ADM treatment — business, data, application and technology
architectures with the supporting principles and decision records — is in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## The analytical stack

| Concern              | Approach                                                                 |
|----------------------|--------------------------------------------------------------------------|
| Time-series forecast | Prophet (multiplicative seasonality, custom Zambian holiday frame) with automatic STL + Holt-Winters + ridge fallback |
| Supervised demand    | `RandomForestRegressor` over calendar, lag, rolling and event features    |
| Viability            | Calibrated `RandomForestClassifier` on self-labelled rolling windows      |
| Anomalies            | `IsolationForest` + robust residual z-score (MAD-scaled)                  |
| Validation           | Rolling-origin CV; MAE, RMSE, MAPE, sMAPE, R², directional accuracy, interval coverage |
| Explainability       | Feature importances, indicator-level narratives, driver decomposition     |
| Visualisation        | Plotly figures built server-side, rendered client-side, re-used for PDF   |

---

## Project layout

```
zampredict/
├── app/
│   ├── __init__.py              Application factory, logging, error handling
│   ├── extensions.py            Extension singletons (no circular imports)
│   ├── navigation.py            Single source of truth for the app shell nav
│   ├── cli.py                   flask bootstrap / seed / run-analytics / doctor
│   ├── models/                  29 tables: identity, reference, data, analytics, audit
│   ├── repositories/            The only modules that issue queries
│   ├── services/
│   │   ├── forecasting/         Kernels, seasonality catalogue, orchestration
│   │   ├── ml/                  Features, evaluation, demand, viability, anomaly, registry
│   │   ├── scoring/             Metric extraction, rubric, composite assessment
│   │   ├── ingestion/           Schema inference, validation, cleaning, de-duplication
│   │   ├── alerts/              Rule set and engine
│   │   ├── simulation/          What-if simulator
│   │   ├── analytics/           KPIs and comparative analytics
│   │   ├── charts/              Plotly theme and figure factory
│   │   └── reporting/           PDF, Excel and CSV generation
│   ├── web/                     Server-rendered blueprints
│   ├── api/v1/                  Versioned REST API
│   ├── security/                Guards, sanitisation, security headers
│   ├── forms/                   WTForms with server-side validation
│   ├── seeds/                   Reference data, plus the optional demo generator
│   ├── templates/               Layouts, macros, pages, emails, error pages
│   └── static/                  Design tokens, components, JS modules, icon sprite
├── migrations/                  Alembic
├── tests/                       120 tests: routes, domain, ML, security
├── docs/                        Architecture, API reference, deployment, ADRs
├── config.py                    Environment-driven configuration
├── run.py / wsgi.py             Development and production entry points
├── docker-compose.yml           PostgreSQL + application
└── Dockerfile
```

---

## Configuration

Everything is environment-driven; see `.env.example` for the annotated list.

| Variable | Default | Purpose |
|----------|---------|---------|
| `APP_ENV` | `development` | `development`, `production` or `testing` |
| `SECRET_KEY` | — | **Required in production.** `python -c "import secrets;print(secrets.token_hex(32))"` |
| `DATABASE_URL` | — | **Required.** PostgreSQL DSN |
| `SESSION_TIMEOUT_MINUTES` | `45` | Idle sign-out |
| `FORECAST_KERNEL` | `auto` | `auto`, `prophet` or `statistical` |
| `FORECAST_HORIZON_DEFAULT` | `90` | Days |
| `MODEL_REGISTRY_DIR` | `var/models` | Where fitted estimators are persisted |
| `MAIL_*` | — | SMTP. When `MAIL_USERNAME`/`MAIL_PASSWORD` are unset, mail is logged instead of sent and the reset link is shown on screen in development. See [`docs/EMAIL_SETUP.md`](docs/EMAIL_SETUP.md) |
| `MAIL_SUPPRESS_SEND` | auto | `true` logs mail instead of sending it. Defaults to `false` as soon as SMTP credentials are present |
| `RATELIMIT_STORAGE_URI` | `memory://` | Use Redis for multi-worker deployments |

The application refuses to start without a PostgreSQL `DATABASE_URL`, and
`ProductionConfig` refuses to start with the development `SECRET_KEY`.

---

## Command-line interface

```bash
flask bootstrap                 # tables + reference data (what a new install needs)
flask bootstrap --demo          # ... plus optional sample businesses and analytics
flask init-db                   # create tables only
flask reset-db --yes            # drop and recreate (destructive)
flask seed-reference            # roles, sectors, provinces, seasonal factors, settings
flask seed-demo                 # optional sample businesses with invented history
flask create-admin              # create or promote an administrator
flask run-analytics [--business-id N]   # train, forecast, score and refresh alerts
flask doctor                    # environment and readiness report
flask mail-test --to you@example.com    # diagnose SMTP and send a test message
flask db migrate -m "..."       # generate a migration
flask db upgrade                # apply migrations
```

---

## REST API

Session-authenticated JSON under `/api/v1`. Successful payloads sit under `data`,
failures under `error`, list endpoints add `meta`. The API is a paid capability:
an account without it receives `402` with `{"error": {"code":
"upgrade_required"}}` rather than an HTML redirect, so a client can branch on
it.

Two endpoints sit outside `/api/v1` because both interfaces share them:
`POST /analysis/run` queues a pipeline run and `GET /analysis/status` returns
`{state, running, progress, step, message, steps_done, steps_total, results,
error, duration, public_id, finished}` for the active business.

```bash
curl -b cookies.txt http://localhost:5000/api/v1/kpis
curl -b cookies.txt -X POST http://localhost:5000/api/v1/forecasts \
     -H 'Content-Type: application/json' \
     -d '{"target":"revenue","horizon_days":90,"confidence":0.9}'
```

Full endpoint list in [`docs/API.md`](docs/API.md), or live at `/api/v1/meta`.

---

## Testing

```bash
pytest                    # 120 tests
pytest -m "not slow"      # skip model training
pytest --cov=app --cov-report=term-missing
```

Tests run against a real PostgreSQL database (`TEST_DATABASE_URL`) because the
schema depends on PostgreSQL-only features. Coverage includes every route, tenant
isolation, the scoring rubric's monotonicity and weight normalisation, forecast
interval behaviour, feature-engineering leakage, ingestion edge cases, simulator
directionality, and the security model.

---

## Deployment

```bash
gunicorn --workers 4 --threads 2 --timeout 180 --bind 0.0.0.0:8000 wsgi:application
```

Checklist before going live:

1. `APP_ENV=production` and a strong `SECRET_KEY`.
2. `SESSION_COOKIE_SECURE=True` behind TLS.
3. `flask db upgrade` on deploy.
4. `RATELIMIT_STORAGE_URI` pointed at Redis if running more than one worker.
5. Persist `var/models` — retraining from scratch is expensive.
6. Monitor `/healthz`.

Details in [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

---

## Documentation

| Document | Contents |
|----------|----------|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | TOGAF ADM: business, data, application and technology architectures |
| [`docs/API.md`](docs/API.md) | Complete REST reference with examples |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Installation, configuration, operations, troubleshooting |
| [`docs/DECISIONS.md`](docs/DECISIONS.md) | Architecture decision records |
| [`docs/DATA_MODEL.md`](docs/DATA_MODEL.md) | Entity reference and relationships |
| [`docs/EMAIL_SETUP.md`](docs/EMAIL_SETUP.md) | Gmail App Password walkthrough and SMTP troubleshooting |
| [`docs/WINDOWS_SETUP.md`](docs/WINDOWS_SETUP.md) | Step-by-step installation on Windows |

---

## Security

PBKDF2-SHA256 password hashing (600,000 iterations), CSRF protection on every
mutating form, a nonce-based Content Security Policy, tenant-scoped queries that
return 404 rather than 403 so record existence is not leaked, account lockout after
repeated failures, idle session timeout, rate limiting on authentication endpoints,
input sanitisation, CSV formula-injection neutralisation, and an append-only audit
trail of every privileged action.

---

## Licence

Prepared as an IS400 capstone project. All Zambian seasonal factor data is
calibrated estimation and is editable from the admin console.
