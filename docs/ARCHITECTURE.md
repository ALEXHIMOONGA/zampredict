# ZamPredict — Enterprise Architecture

**A TOGAF ADM-aligned architecture description**

| | |
|---|---|
| System | ZamPredict — Predictive Analytics for Zambian SME Viability |
| Version | 2.0.0 |
| Framework | TOGAF 9.2 Architecture Development Method |
| Status | Baseline implemented |

---

## Contents

1. [Preliminary Phase — principles and governance](#1-preliminary-phase)
2. [Phase A — Architecture Vision](#2-phase-a--architecture-vision)
3. [Phase B — Business Architecture](#3-phase-b--business-architecture)
4. [Phase C — Data Architecture](#4-phase-c--data-architecture)
5. [Phase C — Application Architecture](#5-phase-c--application-architecture)
6. [Phase D — Technology Architecture](#6-phase-d--technology-architecture)
7. [Phase E — Opportunities and Solutions](#7-phase-e--opportunities-and-solutions)
8. [Phase F — Migration Planning](#8-phase-f--migration-planning)
9. [Phase G — Implementation Governance](#9-phase-g--implementation-governance)
10. [Phase H — Architecture Change Management](#10-phase-h--architecture-change-management)
11. [Requirements Management](#11-requirements-management)

---

## 1. Preliminary Phase

### 1.1 Scope

ZamPredict is a multi-tenant analytics platform serving Zambian small and medium
enterprises across eight economic sectors and all ten provinces. It covers the
capture of trading records, demand forecasting, business viability assessment,
operational alerting, scenario planning, peer benchmarking and reporting.

### 1.2 Architecture principles

| # | Principle | Rationale | Implication |
|---|-----------|-----------|-------------|
| P1 | **Every number is traceable** | An SME owner will act on these figures and may show them to a bank. A number that cannot be explained cannot be defended. | Every score carries the indicator, the raw value, the scale and a plain-language explanation. Every forecast carries its kernel, its validation method and its drivers. |
| P2 | **Localisation is structural, not cosmetic** | Zambian demand cycles are driven by ceremonies, the agricultural calendar and provincial economics that no generic model encodes. | The seasonal factor catalogue is a first-class entity in the data model and a first-class regressor in the forecasting kernel. |
| P3 | **Degrade, never fail** | The platform must run on a lecturer's laptop and on a production server. | Prophet falls back to a full statistical kernel; Kaleido absence degrades PDF charts, not PDF generation; the survival model widens its cohort before giving up. |
| P4 | **Tenant isolation by construction** | Multiple businesses share one database. | Every repository query is scoped by `business_id`; a foreign record returns 404 rather than 403 so existence is not leaked. |
| P5 | **One layer, one responsibility** | The system must remain maintainable past the capstone. | Blueprints → services → repositories → database. `db.session` never appears in a template or a view. |
| P6 | **No synthetic figures in the product** | A demonstration that shows fabricated numbers teaches the user to distrust it. | Every figure on every screen is computed from the tenant's own records. A new installation is empty; demonstration data is opt-in (`flask seed-demo`), written into the database once and then treated exactly like customer data. |
| P7 | **Validate on data the model has not seen** | In-sample accuracy is marketing, not measurement. | Rolling-origin cross-validation everywhere; the headline accuracy is out-of-sample. |
| P8 | **Security is a layer, not a feature** | The platform holds commercially sensitive records. | Hashing, CSRF, CSP, rate limiting, session timeout, sanitisation and an append-only audit trail are cross-cutting concerns applied centrally. |

### 1.3 Governance

Architecture decisions are recorded in [`DECISIONS.md`](DECISIONS.md). Changes to
the domain model require a migration; changes to the seasonal catalogue are made
through the admin console and captured in the audit trail.

---

## 2. Phase A — Architecture Vision

### 2.1 Problem statement

Zambian SMEs plan inventory, staffing and cash from instinct and last month's
takings. The failure modes are predictable: stock arrives after the ceremony
rather than before it, working capital is committed just as the planting-season
squeeze begins, and a slow decline is only noticed once the cash has gone.

Generic analytics tools do not close this gap. They cannot see that Mongu triples
its takings for two weeks in April, that Chipata peaks around Ncwala, or that rural
cash tightens every November. Their holiday sets are Western; their benchmarks are
Western; their assumptions about trading regularity do not hold.

### 2.2 Vision

A platform that an SME owner with a spreadsheet and thirty days of records can use
to answer four questions with evidence:

1. What will I sell over the next quarter, and when are the peaks?
2. Is this business viable, and which specific thing should I fix first?
3. What happens to my profit and cash if I change price, cost or headcount?
4. How do I compare with businesses like mine?

### 2.3 Stakeholders and concerns

| Stakeholder | Primary concerns | How the architecture addresses them |
|-------------|------------------|-------------------------------------|
| SME owner | Will I have stock for the peak? Am I running out of cash? What do I do first? | Forecast with ramp-up windows, cash-runway KPI with hard ceilings on the score, ranked recommendations with effort/impact |
| Financier / bank | Is the projection credible? Is the evidence auditable? | Out-of-sample validation figures stated on every forecast; methodology appendix in every report |
| Platform administrator | Who did what? Is the system healthy? Are the seasonal assumptions right? | Append-only audit trail, system telemetry, editable seasonal catalogue with confidence levels |
| Analyst / researcher | Can I get at the data and the models? | Versioned REST API, model registry with full lineage, CSV/Excel export |
| Assessor | Is this the student's own engineering, and is it correct? | Layered architecture, 120 automated tests, documented rubric, recorded decisions |

### 2.4 Success criteria

- Forecast accuracy measured out-of-sample and stated on screen.
- Every score explainable to an owner without a statistics background.
- No screen displays a placeholder, a stub or a fabricated figure.
- Cold start to a working, populated system in a single command.

---

## 3. Phase B — Business Architecture

### 3.1 Business capability map

```
                        ┌─────────────────────────────┐
                        │   SME DECISION SUPPORT      │
                        └──────────────┬──────────────┘
        ┌──────────────┬───────────────┼───────────────┬──────────────┐
        │              │               │               │              │
┌───────▼──────┐ ┌─────▼──────┐ ┌──────▼─────┐ ┌───────▼─────┐ ┌──────▼──────┐
│ Data         │ │ Demand     │ │ Viability  │ │ Risk &      │ │ Decision    │
│ Management   │ │ Prediction │ │ Assessment │ │ Alerting    │ │ Support     │
├──────────────┤ ├────────────┤ ├────────────┤ ├─────────────┤ ├─────────────┤
│ Capture      │ │ Seasonal   │ │ Health     │ │ Rule        │ │ Scenario    │
│ Import       │ │ modelling  │ │ scoring    │ │ evaluation  │ │ simulation  │
│ Validation   │ │ Model      │ │ Survival   │ │ Anomaly     │ │ Benchmark   │
│ Cleaning     │ │ training   │ │ prediction │ │ detection   │ │ Reporting   │
│ De-dup       │ │ Validation │ │ Explanation│ │ Prioritise  │ │ Export      │
└──────────────┘ └────────────┘ └────────────┘ └─────────────┘ └─────────────┘
        │              │               │               │              │
        └──────────────┴───────────────┼───────────────┴──────────────┘
                        ┌──────────────▼──────────────┐
                        │  PLATFORM ADMINISTRATION    │
                        │  Identity · Seasonal        │
                        │  catalogue · Models · Audit │
                        └─────────────────────────────┘
```

### 3.2 Core business processes

**BP-1 Onboarding.** Register → verify email → create business profile (sector and
province determine which seasonal factors apply) → seed a sector-appropriate
product catalogue → import history.

**BP-2 Data ingestion.** Upload → parse → infer column mapping → validate row by row
→ clean and derive missing fields → de-duplicate against held records → present a
validation report → commit. Every stage is recorded on the dataset.

**BP-3 Forecast production.** Assemble the dense daily series → load the seasonal
catalogue for the province and sector → select a kernel → fit → cross-validate on
held-out periods → persist header, points, drivers and narrative → record the model
run.

**BP-4 Viability assessment.** Extract metrics from the transactional record →
score 26 indicators across six dimensions → compute the weighted composite → apply
ceilings → blend the survival classifier → generate ranked recommendations →
persist with every component and its explanation.

**BP-5 Alerting.** Evaluate 14 rules against the metric snapshot, latest assessment,
latest forecast, anomalies, inventory and peer benchmark → fingerprint → create,
update or auto-resolve.

**BP-6 Decision support.** Adjust levers → re-run the metric pipeline against a
transformed history → compare against the baseline → warn on implausible
assumptions → save the scenario.

**BP-7 Reporting.** Assemble the payload from live services → render charts →
compose the document → persist and serve.

### 3.3 Actors and permissions

| Role | Permissions |
|------|-------------|
| Owner | Full control of their own businesses: view, manage, import, delete, forecast, train, simulate, report, manage alerts |
| Analyst | Everything except record and dataset deletion |
| Support | Read-only visibility plus the audit trail |
| Administrator | All of the above, plus user administration, the seasonal catalogue, the model registry and platform settings |

Roles carry named permissions through a many-to-many association, so a new role is
a data change rather than a code change.

---

## 4. Phase C — Data Architecture

### 4.1 Conceptual model

```
        USER ──owns──< BUSINESS >──classified by──┬── SECTOR
                          │                        └── REGION
                          │
        ┌─────────────────┼────────────────────────────────┐
        │                 │                                │
   ┌────▼─────┐    ┌──────▼──────┐                  ┌──────▼──────┐
   │ DATASET  │    │ OPERATIONAL │                  │ ANALYTICAL  │
   │          │    │ DATA        │                  │ ARTEFACTS   │
   │ · issues │    │ · sales     │                  │ · model run │
   └──────────┘    │ · expenses  │                  │ · forecast  │
        │          │ · inventory │                  │   + points  │
        └─produces─▶ · products  │                  │ · assessment│
                   └─────────────┘                  │   + comps   │
                          │                         │ · anomaly   │
                          └────────feeds───────────▶│ · alert     │
                                                    │ · scenario  │
   SEASONAL FACTOR ───────────regressor────────────▶│ · report    │
   (province + sector scoped)                       └─────────────┘

   AUDIT LOG · ACTIVITY LOG · SYSTEM EVENT · SYSTEM SETTING  (cross-cutting)
```

### 4.2 Logical schema — 29 tables

| Group | Tables |
|-------|--------|
| Identity & access | `users`, `roles`, `permissions`, `role_permissions`, `user_roles`, `businesses` |
| Reference | `sectors`, `regions`, `seasonal_factors`, `sector_benchmarks` |
| Operational | `datasets`, `dataset_issues`, `sales_records`, `expense_records`, `inventory_snapshots`, `product_categories` |
| Analytical | `model_runs`, `forecasts`, `forecast_points`, `viability_assessments`, `score_components`, `anomaly_events`, `alerts`, `scenarios`, `reports` |
| Observability | `audit_logs`, `activity_logs`, `system_events`, `system_settings` |

### 4.3 Design decisions

**Normalisation.** Third normal form throughout, with two deliberate exceptions:
`businesses` caches the latest health score, viability score, band and scoring
timestamp so that list views do not need a correlated subquery per row; and
`viability_assessments` stores the metric snapshot as JSONB so a historical
assessment remains reproducible even after the rubric changes.

**Integrity.** Foreign keys everywhere, with `ON DELETE CASCADE` down ownership
chains and `ON DELETE SET NULL` for optional references such as `triggered_by`.
Check constraints enforce domain rules at the database level — score ranges, month
and day bounds, non-negative revenue and quantity, positive multipliers.

**De-duplication.** Both `sales_records` and `expense_records` carry a `row_hash`
with a unique constraint on `(business_id, row_hash)`, so a duplicate row cannot be
inserted even if the application layer were bypassed. Datasets additionally carry a
`content_hash` so the same file cannot be imported twice.

**Indexing.** Composite indexes match the access patterns actually used:
`(business_id, transaction_date)` for series assembly,
`(business_id, category_id, transaction_date)` for per-line forecasting,
`(business_id, status, priority)` for the alert queue,
`(business_id, purpose, is_active)` for model resolution.

**Time.** Every timestamp is `TIMESTAMP WITH TIME ZONE` and stored in UTC. Trading
dates are `DATE` because a trading day is a calendar concept, not an instant.

**JSONB.** Used for genuinely schemaless payloads — model metrics, hyperparameters,
cross-validation folds, forecast summaries, scenario assumptions, audit before/after
states — where the shape legitimately varies by algorithm and forcing a fixed schema
would mean either sparse columns or a key-value table.

### 4.4 Data quality

Validation happens at ingestion, and its findings are persisted rather than
discarded: `dataset_issues` records the row, column, severity, code, message and
raw value for every finding, so a rejected row can be traced back to its cause
months later. Derived fields (revenue from quantity × price, cost from the product
line's unit cost) are counted separately as `repaired_rows` so the user knows how
much of the imported data was inferred.

---

## 5. Phase C — Application Architecture

### 5.1 Layer model

```
┌────────────────────────────────────────────────────────────────────┐
│ PRESENTATION                                                        │
│   app/web/*          13 server-rendered blueprints                  │
│   app/api/v1/*       versioned REST API, same services              │
│   app/templates/*    layouts, macros, pages, emails, errors         │
│   app/static/*       design tokens, components, JS modules, sprite  │
│   app/forms/*        WTForms server-side validation                 │
└───────────────────────────────┬────────────────────────────────────┘
                                │  typed domain errors ▲
                                ▼  service calls       │
┌────────────────────────────────────────────────────────────────────┐
│ APPLICATION SERVICES — own use cases and transaction boundaries     │
│                                                                     │
│  forecasting/   engine · kernels (Prophet | statistical) · catalogue│
│  ml/            features · evaluation · demand · viability · anomaly│
│                 · registry                                          │
│  scoring/       metrics · rubric · viability_service                │
│  ingestion/     schema · importer                                   │
│  alerts/        rules · engine                                      │
│  simulation/    simulator                                           │
│  analytics/     kpi_service · comparative                           │
│  charts/        theme · builder                                     │
│  reporting/     report_service · pdf_report                         │
│  auth · business · audit · notifications                            │
└───────────────────────────────┬────────────────────────────────────┘
                                ▼
┌────────────────────────────────────────────────────────────────────┐
│ DOMAIN — repositories (sole query surface) + SQLAlchemy models      │
└───────────────────────────────┬────────────────────────────────────┘
                                ▼
┌────────────────────────────────────────────────────────────────────┐
│ INFRASTRUCTURE — PostgreSQL · Alembic · filesystem registry · SMTP  │
└────────────────────────────────────────────────────────────────────┘
```

### 5.2 Key application components

**ForecastEngine** — assembles the series, resolves the seasonal catalogue for the
business, selects a kernel, executes it, cross-validates, and persists the model
run, forecast header, point series, drivers and narrative in one transaction. If
Prophet raises at any point, the engine catches it, records why on the model run,
and re-executes with the statistical kernel: the user gets a forecast, and the
administrator gets the reason in the registry.

**SeasonalityCatalogue** — the localisation core. Loads the factors matching the
business's province and sector (provincial entries override the national entry of
the same name), materialises each factor's window for every year in range, and
exposes three views: a per-factor 0–1 intensity matrix for regression, a combined
multiplicative uplift series, and a Prophet-shaped holiday frame. Intensity is
trapezoidal — ramp up over the lead days, plateau across the event, ramp down over
the lag days — because demand builds before a ceremony and decays after it.

**ViabilityService** — extracts metrics, scores 26 indicators through explicit
piecewise scales, composes the weighted result, applies ceilings, blends the
survival classifier with a weight proportional to the evidence behind it, and emits
ranked recommendations drawn from a documented playbook.

**DataImporter** — the full ingestion pipeline in one service: parse, infer, coerce,
validate, clean, derive, de-duplicate internally and against held records, profile,
preview and commit.

**ScenarioSimulator** — transforms a copy of the projection and re-runs it through
the same arithmetic that produces the live figures, so a scenario and a live figure
can never disagree about how profit is computed.

**ModelRegistry** — persists fitted estimators to `var/models/business_<id>/<purpose>/v<n>.joblib`
with a JSON sidecar, prunes to the last N versions, and reports disk usage.

### 5.3 Cross-cutting concerns

| Concern | Mechanism |
|---------|-----------|
| Authentication | Flask-Login, PBKDF2-SHA256 (600k iterations), strong session protection |
| Authorisation | Role and permission decorators plus ownership resolution returning 404 |
| CSRF | Flask-WTF on every mutating form; the API is session-authenticated and exempt |
| Headers | Per-request nonce CSP, `nosniff`, `DENY` framing, referrer policy, permissions policy, HSTS under TLS |
| Rate limiting | Flask-Limiter on registration, sign-in and password reset |
| Sanitisation | Unicode normalisation, control-character stripping, script/event-handler removal, CSV formula neutralisation |
| Audit | `AuditService` writes an append-only trail plus a user-facing activity feed |
| Errors | Typed domain exceptions translated once, centrally, into HTML or JSON |
| Observability | Request IDs, response timing, slow-request logging, rotating file logs, system telemetry |

### 5.4 Presentation

A single design-token file drives colour, type, spacing, radius, elevation and
motion; components consume tokens only. Dark mode is a token override, so no
component needs a dark-specific rule. Charts are produced server-side as Plotly
specifications, embedded as JSON, rendered client-side, re-themed on theme change,
and re-rendered to PNG by Kaleido for PDF — one specification, three destinations.

JavaScript is framework-free and organised as small modules over a shared `ZP`
namespace, loaded with `defer` and coordinated through a ready queue.

---

## 6. Phase D — Technology Architecture

### 6.1 Stack

| Layer | Technology | Why |
|-------|------------|-----|
| Runtime | Python 3.11+ | The scientific stack lives here |
| Web framework | Flask 3 | Explicit, small, teaches the layering rather than hiding it |
| ORM | SQLAlchemy 2.0 (typed) | Mature, transparent SQL, `Mapped[]` typing |
| Database | PostgreSQL 14+ | JSONB, partial and GIN indexes, window functions, `date_trunc` |
| Migrations | Alembic via Flask-Migrate | Reproducible schema evolution |
| Forecasting | Prophet; statsmodels fallback | Best-in-class with custom holidays; a real fallback for constrained hosts |
| ML | scikit-learn 1.5 | Pipelines, calibration, stratified CV |
| Data | pandas, NumPy, SciPy | Series assembly and feature engineering |
| Charts | Plotly + Kaleido | Interactive on screen, static in PDF, one specification |
| Documents | ReportLab, XlsxWriter | Full control over layout; no headless browser dependency |
| Server | Gunicorn | Standard WSGI |
| Container | Docker Compose | Reproducible local stack |

### 6.2 Deployment view

```
                    ┌──────────────────────┐
   Browser ────────▶│  TLS terminator      │   HSTS, compression
                    │  (nginx / platform)  │
                    └──────────┬───────────┘
                               │
                    ┌──────────▼───────────┐
                    │  Gunicorn            │   4 workers × 2 threads
                    │  wsgi:application    │   180 s timeout (training)
                    └──────────┬───────────┘
              ┌────────────────┼─────────────────┐
              ▼                ▼                 ▼
      ┌───────────────┐ ┌─────────────┐ ┌────────────────┐
      │ PostgreSQL 14+│ │ var/models  │ │ SMTP (optional)│
      │ pooled, pre-  │ │ joblib +    │ │ falls back to  │
      │ ping, recycle │ │ JSON sidecar│ │ log output     │
      └───────────────┘ └─────────────┘ └────────────────┘
```

### 6.3 Non-functional characteristics

| Attribute | Approach | Observed |
|-----------|----------|----------|
| Performance | Composite indexes, aggregate-in-SQL, cached rollups, pagination, response timing header | Dashboard renders in well under a second on ~4,300 records |
| Scalability | Stateless workers; session and rate-limit state externalisable to Redis | Horizontal |
| Training cost | Bounded by CV folds and tree counts; artefacts cached in the registry | ~8 s demand model, ~8 s survival model, ~4 s forecast per business |
| Availability | `/healthz` probes the database and the kernel; container healthcheck | — |
| Recoverability | Migrations plus standard PostgreSQL backup; model artefacts regenerable | — |
| Security | See §5.3 | — |
| Accessibility | Semantic landmarks, skip link, ARIA labelling, visible focus rings, `prefers-reduced-motion`, keyboard-operable controls | — |

---

## 7. Phase E — Opportunities and Solutions

Work packages delivered, in dependency order:

| # | Work package | Delivers |
|---|--------------|----------|
| WP1 | Foundation | Configuration, extensions, application factory, logging, error handling |
| WP2 | Domain model | 29 tables, constraints, indexes, migrations |
| WP3 | Repository layer | Query surface for every aggregate |
| WP4 | Ingestion | Schema inference, validation, cleaning, de-duplication |
| WP5 | Seasonality | Catalogue, intensity curves, regressor construction |
| WP6 | Forecasting | Kernels, engine, cross-validation |
| WP7 | Machine learning | Features, demand model, survival model, anomaly detection, registry |
| WP8 | Scoring | Metrics, rubric, composite assessment, recommendations |
| WP9 | Alerting & simulation | Rule set, engine, what-if simulator |
| WP10 | Analytics & reporting | KPIs, benchmarking, charts, PDF/Excel/CSV |
| WP11 | Presentation | Design system, 34 templates, API v1 |
| WP12 | Quality | 120 tests, optional demonstration cohort, documentation |

---

## 8. Phase F — Migration Planning

**Baseline.** A Flask application with mixed concerns: SQL in views, business logic
in templates, a single flat model module, no validated ingestion, no model registry,
no cross-validation and no audit trail.

**Target.** The layered architecture described above.

**Approach.** Rebuilt rather than refactored. The prior codebase carried structural
decisions — session access in views, business rules in templates, no separation
between reference and transactional data — that could not be unwound incrementally
without touching every file anyway. The domain concepts that were sound (the
Zambian ceremony catalogue, sector and region as first-class dimensions, the
viability idea) were carried forward and given a proper home.

**Data migration.** The prior `SalesData` shape maps cleanly onto `sales_records`
through the standard CSV import path — export from the old schema, import through
the ingestion pipeline, and the data gains validation and de-duplication on the way
in.

---

## 9. Phase G — Implementation Governance

### 9.1 Compliance checks

| Check | How it is enforced |
|-------|--------------------|
| No SQL outside repositories | Reviewed; services and blueprints import repositories, never `select` |
| No business logic in templates | Templates receive prepared view models; the only computation is formatting |
| Every score explainable | `ScoreComponent.explanation` is `NOT NULL`; a test asserts every component carries one |
| Every alert actionable | Tests assert every alert has an explanation and a recommendation |
| Tenant isolation | Test asserts a foreign business returns 404 |
| No look-ahead leakage | Tests assert rolling features use only strictly earlier rows and that CV never trains past the cut-off |
| Rubric integrity | Tests assert scale monotonicity and weight normalisation |

### 9.2 Test coverage

120 automated tests: route rendering and access control for every page, API
envelopes, chart endpoints, security headers, tenant isolation, seasonality window
and intensity mathematics, ingestion edge cases, metric extraction, rubric
properties, scoring ceilings, evaluation metrics, cross-validation ordering,
forecast interval behaviour, simulator directionality and elasticity, alert quality
and de-duplication, password policy, lockout, token expiry and input sanitisation.

---

## 10. Phase H — Architecture Change Management

**Extension points that require no architectural change:**

- A new seasonal factor — add it in the admin console.
- A new sector or province — a reference-data row.
- A new alert rule — one decorated function in `app/services/alerts/rules.py`.
- A new scoring indicator — one `Indicator` entry in the rubric.
- A new chart — one factory function in the chart builder.
- A new forecasting kernel — implement `fit_predict` and register it in `select_kernel`.

**Changes that would require architectural review:** multi-currency support,
real-time streaming ingestion, cross-tenant data sharing, and moving model training
out of the request/CLI process into a task queue (the natural next step at scale).

---

## 11. Requirements Management

| ID | Requirement | Where it is met |
|----|-------------|-----------------|
| R1 | Predict seasonal demand | `services/forecasting/` — Prophet and statistical kernels with the localised catalogue |
| R2 | Predict business viability | `services/scoring/` + `services/ml/viability_model.py` |
| R3 | Analyse business performance | `services/analytics/`, analytics and dashboard surfaces |
| R4 | Upload business datasets | `services/ingestion/`, import wizard with validation report |
| R5 | Train prediction models | Demand, survival and anomaly models with a versioned registry |
| R6 | Generate reports | PDF, Excel, CSV and a print view |
| R7 | Monitor financial health | Health, viability, risk and cash-runway KPIs with ceilings |
| R8 | Receive intelligent alerts | 14-rule engine with severity, priority, explanation and recommendation |
| R9 | Compare business performance | Peer, sector, provincial and period-on-period comparison |
| R10 | Simulate business scenarios | 14-lever what-if simulator with plausibility warnings |
| R11 | Manage historical records | Data workspace with search, filter, sort, bulk actions and export |
| R12 | Make data-driven decisions | Ranked recommendations tied to the specific indicator that produced them |
| R13 | Localised seasonal forecasting | 29-factor Zambian catalogue scoped by province and sector |
| R14 | Visualisation | 20 Plotly chart types with export, dark-mode support and PDF re-use |
| R15 | Role-based access | Roles, named permissions, guards and the admin console |
| R16 | Audit and compliance | Append-only audit trail, activity feed and system telemetry |
