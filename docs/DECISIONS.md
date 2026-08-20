# Architecture Decision Records

Each record states the decision, why it was taken, and what it costs.

---

## ADR-001 — PostgreSQL is a hard requirement

**Decision.** The application refuses to start on any other database.

**Why.** The schema uses JSONB for model metrics, hyperparameters, CV folds,
forecast summaries, scenario assumptions and audit states; `date_trunc` and window
functions for aggregation; composite and partial indexes matched to real access
patterns; and timezone-aware timestamps throughout. Supporting SQLite as well would
mean either abandoning those or maintaining two code paths — and the second option
is how subtle production-only bugs are born.

**Cost.** A developer cannot run the project without a database server. Mitigated
by `docker compose up`, which provides one.

---

## ADR-002 — Prophet with an automatic statistical fallback

**Decision.** Prophet is preferred. If it is absent, fails to import, or raises
during fitting, an STL + Holt-Winters + ridge-regression ensemble takes over
automatically and the reason is recorded on the model run.

**Why.** Prophet handles custom holiday frames better than anything else available,
which is exactly what the Zambian catalogue needs. But it depends on CmdStan, which
fails to build on Windows often enough that a hard dependency would make the
project undemonstrable on an assessor's machine.

The fallback is not a stub. It decomposes the series with STL, extrapolates the
trend with damping, extends weekly seasonality from the observed day-of-week
profile, fits Holt-Winters and a ridge regression over calendar and seasonal-factor
regressors, blends the three by inverse in-sample error, and derives prediction
intervals from residual dispersion widened by the square root of the horizon step.

**Cost.** Two kernels to maintain. Accepted: the fallback is also what
cross-validation uses, so it is exercised on every forecast regardless.

**Note.** `cmdstanpy` is pinned to 1.2.4. Versions from 1.2.5 reject the trimmed
CmdStan tree that the prophet 1.1.6 wheel ships, which would silently force the
fallback on every install.

---

## ADR-003 — Viability labels are derived from the data, not assumed

**Decision.** The survival classifier trains on rolling historical windows labelled
by what actually happened next: the following 90 days show non-negative cumulative
gross profit against operating cost, no revenue collapse beyond 45%, and at least
30% trading-day coverage.

**Why.** The alternative — hand-labelling businesses as "viable" or "failing" —
would encode the author's opinion and teach the model nothing. Self-supervision from
the realised outcome makes the model answer a real question: given what this
business looked like then, did it hold up?

Features are computed strictly from data available at the cut-off, so there is no
look-ahead leakage.

**Cost.** Needs at least 270 days of history per window and both outcome classes
present. When the sector cohort cannot supply that, the cohort widens to the whole
platform; if it still cannot, the rubric-only score is used and the UI says so.

---

## ADR-004 — Headline forecast accuracy is stated on weekly buckets

**Decision.** `forecast_accuracy` is `100 − weekly MAPE` from rolling-origin
cross-validation. The daily figure is computed and retained alongside it.

**Why.** Daily MAPE on SME takings is dominated by day-to-day noise that no model
can remove — a single quiet Tuesday can swing it. Businesses order stock and plan
cash weekly, so the weekly-bucket error is the number that corresponds to a real
planning decision. Reporting daily MAPE as the headline would understate usable
accuracy; reporting in-sample error would overstate it.

**Cost.** Two numbers to explain. The UI labels which basis it is showing, and the
report methodology appendix states it explicitly.

---

## ADR-005 — Composite scores carry ceilings

**Decision.** A business that has exhausted its cash while still burning it cannot
score above 42. A net loss beyond 15% caps the score at 50. Records more than 120
days stale cap it at 62. Each applied ceiling is explained in the assessment
summary.

**Why.** A weighted composite can be gamed by its own arithmetic. A failing business
with excellent record-keeping, high gross margin and consistent trading days scored
54 — "stable" — in testing, while being out of cash and losing 24% of turnover.
That is not a rounding problem; it is the composite masking a fatal condition, and
it would be actively harmful advice.

**Cost.** The score is no longer a pure weighted mean. Accepted, and documented on
screen wherever a ceiling applies.

---

## ADR-006 — Repositories are the only query surface

**Decision.** `select`, `session.execute` and `session.add` appear in repositories
and in service transaction boundaries. Never in a blueprint, never in a template.

**Why.** It makes query behaviour testable in isolation, keeps tenant scoping in one
enforceable place, and stops the N+1 problems that follow from lazy loading inside
a template loop.

**Cost.** More files, and some indirection for simple reads. Worth it the first time
a query needs an index or a tenant guard.

---

## ADR-007 — Charts are built server-side and rendered in three places

**Decision.** Plotly figures are constructed in Python as plain dictionaries,
embedded as JSON, rendered client-side by `Plotly.react`, and re-rendered to PNG by
Kaleido for PDF.

**Why.** One specification means the on-screen chart and the printed chart cannot
disagree. Theme, colour, grid weight and hover behaviour are defined once. The
client stays framework-free.

**Cost.** Figure payloads add page weight. Mitigated by trimming the visible history
window on dense charts, and by a JSON sanitiser that converts NaN to null so a
single missing pivot cell cannot break a chart at parse time.

---

## ADR-008 — Tenant isolation returns 404, not 403

**Decision.** Requesting a record belonging to another account returns "not found".

**Why.** `403` confirms the record exists, which is an information leak. `404` says
nothing.

**Cost.** Slightly less helpful for a user who genuinely mistyped an ID. Acceptable.

---

## ADR-009 — The seasonal catalogue is data, not code

**Decision.** Seasonal factors live in a table, are editable from the admin console,
and carry a confidence level that scales their applied effect.

**Why.** The multipliers are calibrated estimates. An administrator who has better
local knowledge — or a year of evidence from the platform's own data — must be able
to correct them without a deployment. Confidence makes the uncertainty explicit
rather than hiding it behind a point estimate.

**Cost.** A misconfigured factor degrades forecasts. Mitigated by check constraints,
an audit trail on every change, and the ability to re-import the curated defaults.

---

## ADR-010 — Demonstration data is opt-in, generated into the database, and then treated as real

**Decision.** A new installation is empty. `flask bootstrap` creates the schema
and the reference catalogue and stops; the first account, the first business and
the first sales record all come from the user. Demonstration content is a
separate, explicit opt-in — `flask seed-demo`, or `flask bootstrap --demo`.

When it is asked for, `flask seed-demo` runs a small simulation of Zambian SME trading —
growth trajectories, weekly rhythm, month-end payroll effects, sector-specific
margins, supply disruptions and genuine responses to the seasonal catalogue — and
writes the result as ordinary records.

**Why.** Hard-coded demo figures on a dashboard are the clearest possible signal
that a system does not work. Generating real data means the forecasting, scoring,
anomaly and alerting engines have something real to find, and every figure the
reviewer sees was computed by the same code path a customer would use.

Operating costs are set as a realistic share of each business's expected gross
profit so that the seeded cohort spans the full range of health bands, including
one business that is genuinely failing.

**Consequence.** Nothing in the application may depend on seeded content being
present. Empty states are a first-class design problem, not an edge case, because
the empty account is the normal starting condition for every real user.

**Cost.** Seeding takes a few minutes. Worth it.
