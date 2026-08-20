# ZamPredict REST API — v1

Base path: `/api/v1`

## Authentication

Session-based. Sign in through `/auth/login` and reuse the session cookie.

```bash
curl -c cookies.txt -b cookies.txt -X POST http://localhost:5000/auth/login \
     -d 'email=you@business.co.zm' -d 'password=your-password' \
     -d "csrf_token=$CSRF"

curl -b cookies.txt http://localhost:5000/api/v1/kpis
```

Unauthenticated calls return `401` with `error.code = "unauthenticated"`.
`/api/v1/meta` and `/api/v1/health` are public.

## Response envelope

Success:

```json
{ "data": { }, "meta": { "page": 1, "per_page": 25, "total": 412, "pages": 17 } }
```

Failure:

```json
{ "error": { "code": "insufficient_data",
             "message": "At least 30 days of trading history are needed…",
             "details": { "required": 30, "available": 12 } } }
```

| Status | Meaning |
|--------|---------|
| 200 / 201 | Success |
| 401 | Not signed in |
| 403 | Signed in, not permitted |
| 404 | Not found, or belongs to another tenant |
| 409 | Conflict (duplicate) |
| 422 | Validation or insufficient data |
| 429 | Rate limited |
| 500 | Unexpected — `error.request_id` correlates with the server log |

## Scoping

Endpoints operate on the active business from the session. Pass
`?business_id=<id>` (or `business_id` in a JSON body) to target another business
you own; anything you do not own returns `404`.

---

## Endpoints

### Meta

| Method | Path | Description |
|--------|------|-------------|
| GET | `/meta` | Version, currency, kernel availability, endpoint list |
| GET | `/health` | Database liveness |
| GET | `/reference` | Sectors and provinces |

### Businesses and KPIs

| Method | Path | Description |
|--------|------|-------------|
| GET | `/businesses` | Businesses on the account |
| GET | `/kpis?window=90` | Dashboard KPI cards, metric snapshot, alert counts |
| GET | `/kpis/live` | Lightweight seven-day counters for polling |
| GET | `/metrics?window=180` | Full metric snapshot |

### Records

| Method | Path | Description |
|--------|------|-------------|
| GET | `/records` | Paginated sales records. `q`, `sort`, `dir`, `page`, `per_page` |
| GET | `/records/series` | Dense daily series |
| GET | `/categories` | Product and service lines |

### Forecasting

| Method | Path | Description |
|--------|------|-------------|
| GET | `/forecasts` | Recent forecast headers |
| GET | `/forecasts/latest?target=revenue` | Latest forecast with points, drivers, seasonality |
| POST | `/forecasts` | Generate. Body: `target`, `horizon_days`, `confidence` |
| GET | `/forecasts/<id>` | One forecast in full |
| GET | `/forecasts/<id>/chart` | Ready-to-render Plotly figure |
| GET | `/seasonality?horizon=365` | Applicable factors and their materialised windows |

```bash
curl -b cookies.txt -X POST http://localhost:5000/api/v1/forecasts \
     -H 'Content-Type: application/json' \
     -d '{"target":"revenue","horizon_days":90,"confidence":0.9}'
```

### Models

| Method | Path | Description |
|--------|------|-------------|
| GET | `/models` | Training history with metrics and lineage |
| POST | `/models/train` | Body: `{"model": "demand" \| "viability" \| "anomaly"}` |
| GET | `/models/demand/predict?horizon=30` | Recursive multi-step prediction |
| GET | `/anomalies` | Summary plus flagged days |

### Viability

| Method | Path | Description |
|--------|------|-------------|
| GET | `/viability` | Latest assessment with components and recommendations |
| POST | `/viability` | Run one. Body: `window_days` |
| GET | `/viability/trend` | Score history |
| GET | `/viability/<id>` | One assessment |

### Alerts

| Method | Path | Description |
|--------|------|-------------|
| GET | `/alerts` | Paginated. `status`, `severity`, `category`, `q` |
| POST | `/alerts/evaluate` | Re-run the rule engine |
| POST | `/alerts/<id>/acknowledge` \| `/resolve` \| `/dismiss` | Update state |

### Scenarios and analytics

| Method | Path | Description |
|--------|------|-------------|
| GET | `/scenarios/levers` | Lever definitions with bounds, defaults and help text |
| POST | `/scenarios/simulate` | Body: `assumptions`, `horizon_days` |
| GET | `/scenarios` | Saved scenarios |
| GET | `/analytics/comparison?window=90` | Period-on-period comparison |
| GET | `/analytics/benchmark?window=180` | Peer, sector and provincial position |

### Charts

`GET /charts/<name>` returns a Plotly figure dictionary. Valid names:
`revenue_trend`, `monthly`, `categories`, `category_bar`, `expenses`, `weekday`,
`heatmap`, `cash_flow`, `health_gauge`, `radar`, `score_trend`.
An unknown name returns `404` with the valid list in `error.details.available`.

---

## Rate limits

Default `600/hour; 60/minute`. Authentication endpoints are stricter:
registration `12/hour`, sign-in `20 per 15 minutes`, password reset `8/hour`.
Limits are advertised in the `X-RateLimit-*` response headers.

## Useful response headers

| Header | Meaning |
|--------|---------|
| `X-Request-Id` | Correlates with the server log |
| `X-Response-Time` | Server processing time |
| `Content-Security-Policy` | Per-request nonce policy |
