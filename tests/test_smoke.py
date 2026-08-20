"""Route-level smoke tests: every page renders and every guard holds."""

from __future__ import annotations

import pytest

PUBLIC_ROUTES = ["/", "/platform", "/healthz", "/auth/login", "/auth/register", "/auth/forgot-password"]

AUTHENTICATED_ROUTES = [
    "/dashboard/",
    "/dashboard/live",
    "/data/",
    "/data/import",
    "/data/products",
    "/data/expenses",
    "/data/inventory",
    "/data/records/new",
    "/forecasting/",
    "/forecasting/anomalies",
    "/forecasting/models",
    "/viability/",
    "/analytics/",
    "/analytics/benchmark",
    "/analytics/seasonality",
    "/alerts/",
    "/scenarios/",
    "/reports/",
    "/reports/preview",
    "/settings/",
    "/settings/businesses",
    "/settings/businesses/new",
]

API_ROUTES = [
    "/api/v1/meta",
    "/api/v1/health",
    "/api/v1/reference",
    "/api/v1/businesses",
    "/api/v1/kpis",
    "/api/v1/metrics",
    "/api/v1/records",
    "/api/v1/records/series",
    "/api/v1/categories",
    "/api/v1/forecasts",
    "/api/v1/models",
    "/api/v1/alerts",
    "/api/v1/anomalies",
    "/api/v1/scenarios/levers",
    "/api/v1/analytics/comparison",
    "/api/v1/analytics/benchmark",
]


@pytest.mark.parametrize("path", PUBLIC_ROUTES)
def test_public_routes_render(client, path):
    response = client.get(path)
    assert response.status_code == 200, f"{path} returned {response.status_code}"


@pytest.mark.parametrize("path", AUTHENTICATED_ROUTES)
def test_authenticated_routes_require_login(client, path):
    response = client.get(path, follow_redirects=False)
    assert response.status_code in (301, 302), f"{path} did not redirect anonymous users"
    assert "/auth/login" in response.headers.get("Location", "")


@pytest.mark.parametrize("path", AUTHENTICATED_ROUTES)
def test_authenticated_routes_render(auth_client, business, path):
    response = auth_client.get(path)
    assert response.status_code == 200, f"{path} returned {response.status_code}"
    assert b"Internal Server Error" not in response.data


@pytest.mark.parametrize("path", API_ROUTES)
def test_api_routes(auth_client, business, path):
    response = auth_client.get(path)
    assert response.status_code == 200, f"{path} returned {response.status_code}"
    payload = response.get_json()
    assert payload is not None and "data" in payload


def test_api_requires_authentication(client):
    response = client.get("/api/v1/kpis")
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "unauthenticated"


def test_unknown_chart_returns_404(auth_client, business):
    response = auth_client.get("/api/v1/charts/does-not-exist")
    assert response.status_code == 404
    assert "available" in response.get_json()["error"]["details"]


@pytest.mark.parametrize(
    "name",
    ["revenue_trend", "monthly", "categories", "expenses", "weekday", "heatmap",
     "cash_flow", "health_gauge", "radar", "score_trend", "category_bar"],
)
def test_chart_endpoints(auth_client, business, name):
    response = auth_client.get(f"/api/v1/charts/{name}")
    assert response.status_code == 200
    figure = response.get_json()["data"]
    assert "data" in figure and "layout" in figure


def test_404_page(auth_client):
    response = auth_client.get("/no-such-page")
    assert response.status_code == 404


def test_admin_blocked_for_non_admin(auth_client, business):
    response = auth_client.get("/admin/")
    assert response.status_code == 403


def test_security_headers_present(client):
    response = client.get("/")
    for header in ("Content-Security-Policy", "X-Content-Type-Options", "X-Frame-Options",
                   "Referrer-Policy", "X-Request-Id"):
        assert header in response.headers


def test_tenant_isolation(auth_client, business, db):
    """A business belonging to another user must 404, not 403 or 200."""
    from app.models import User
    from app.repositories import ReferenceRepository
    from app.services.business_service import BusinessService

    other = User(email="other@test.zm", full_name="Other Owner", email_verified=True)
    other.set_password("OtherPassword123")
    db.session.add(other)
    db.session.flush()
    reference = ReferenceRepository()
    foreign = BusinessService().create(
        other,
        name="Foreign Traders",
        sector_id=reference.sector_by_code("retail").id,
        region_id=reference.region_by_code("lusaka").id,
    )
    db.session.commit()

    response = auth_client.get(f"/settings/businesses/{foreign.id}")
    assert response.status_code == 404
