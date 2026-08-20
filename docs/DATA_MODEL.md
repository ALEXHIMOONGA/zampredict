# Data Model Reference

29 tables. PostgreSQL 14+. All timestamps are `TIMESTAMP WITH TIME ZONE` in UTC;
trading dates are `DATE` because a trading day is a calendar concept.

## Identity and access

**`users`** — email (unique), PBKDF2 hash, name, phone, job title, avatar colour,
locale, timezone, status, email verification token and timestamp, reset token and
expiry, failed-login counter, lockout expiry, last sign-in time and address,
notification preferences, JSONB preferences, opaque `public_id`.

**`roles`** / **`permissions`** / **`role_permissions`** / **`user_roles`** —
four roles (owner, analyst, support, admin) over twelve named permissions,
associated many-to-many so a new role is a data change.

**`businesses`** — owner, sector, region, registered and trading names, PACRA
number, address, contact, founding date, headcount, monthly operating cost, opening
cash balance, target gross margin, currency, cached health/viability/band/scored-at,
JSONB settings, `public_id`. Unique on `(owner_id, name)`.

## Reference data

**`sectors`** — code, name, typical gross margin, inventory turnover, expense ratio,
seasonality strength, icon, sort order. Eight rows.

**`regions`** — code, name, province, capital, population, coordinates, economic
notes. Ten rows, one per Zambian province.

**`seasonal_factors`** — name, type (ceremony, holiday, agricultural, economic,
school), start and end month/day, region code, optional sector code, impact
multiplier, confidence, lead and lag days, description, source, JSONB extras,
active flag. Twenty-nine rows. Check constraints bound the months, days and
multiplier.

**`sector_benchmarks`** — rolling aggregates for comparative analytics.

## Operational data

**`datasets`** — business, uploader, stored and original filename, content hash,
byte size, source, status, row/accepted/rejected/duplicate/repaired counts, period
covered, JSONB column mapping and profile, committed timestamp.

**`dataset_issues`** — row number, column, severity, code, message, raw value.

**`sales_records`** — business, dataset, category, transaction date, quantity, unit
price, revenue, cost of goods, discount, customer count, channel, source, row hash,
notes. Unique on `(business_id, row_hash)`; indexed on `(business_id,
transaction_date)` and `(business_id, category_id, transaction_date)`; check
constraints on non-negative quantity and revenue.

**`expense_records`** — business, dataset, date, category, description, amount,
recurring flag, source, row hash. Unique on `(business_id, row_hash)`.

**`inventory_snapshots`** — business, category, snapshot date, units on hand, unit
cost, reorder level, days of cover. Unique on `(business_id, category_id,
snapshot_date)`.

**`product_categories`** — business, name, kind, unit, unit cost, unit price,
reorder level, seasonal flag, peak months. Unique on `(business_id, name)`.

## Analytical artefacts

**`model_runs`** — business, trigger, purpose, algorithm, version, status, training
and validation rows, JSONB feature names, hyperparameters, metrics, CV folds and
feature importances, artefact path, kernel note, error message, timings, active
flag. Indexed on `(business_id, purpose, is_active)`.

**`forecasts`** — business, model run, category, requester, target, horizon,
granularity, kernel, confidence level, history bounds, JSONB summary, seasonality
and drivers, narrative.

**`forecast_points`** — forecast, date, predicted, lower and upper bounds, trend,
seasonal, factor uplift, factor labels, history flag, actual.

**`viability_assessments`** — business, requester, assessed-at, window, eight
scores, band, confidence, survival probability, summary, JSONB metric snapshot and
recommendations. Check constraints bound the scores to 0–100.

**`score_components`** — assessment, dimension, label, score, weight, contribution,
raw value, unit, benchmark, direction, explanation (`NOT NULL`), sort order.

**`anomaly_events`** — business, model run, observed date, metric, observed and
expected value, deviation, anomaly score, direction, method, explanation.

**`alerts`** — business, rule code, category, severity, status, priority, title,
message, explanation, recommendation, metric and threshold values, JSONB context,
fingerprint, acknowledgement and resolution timestamps, expiry. Indexed on
`(business_id, status, priority)` and `(business_id, fingerprint)`.

**`scenarios`** — business, creator, name, description, horizon, JSONB assumptions,
baseline, projection, delta and series, pinned flag.

**`reports`** — business, generator, kind, format, title, period, file path and
size, JSONB parameters, download count.

## Observability

**`audit_logs`** — actor, action, entity type and id, description, JSONB before and
after states, IP address, user agent, request id, outcome. Append-only.

**`activity_logs`** — the user-facing feed: user, business, action, entity, summary,
JSONB payload, icon.

**`system_events`** — level, component, message, JSONB context, duration, request
id, resolved flag.

**`system_settings`** — key, value, value type, group, label, description, editable
flag. Edited from the admin console.

## Cascade behaviour

Deleting a user removes their businesses and everything below them. Deleting a
business removes its records, datasets, models, forecasts, assessments, alerts,
scenarios and reports. Optional references — `triggered_by`, `requested_by`,
`acknowledged_by`, `generated_by` — are `SET NULL` so history survives the deletion
of a user account.
