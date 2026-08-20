"""Single source of truth for the application shell navigation."""

from __future__ import annotations

from dataclasses import dataclass, field

from flask import request, url_for
from flask_login import current_user


@dataclass(slots=True)
class NavItem:
    label: str
    endpoint: str
    icon: str
    description: str = ""
    admin_only: bool = False
    badge_key: str | None = None

    @property
    def url(self) -> str:
        try:
            return url_for(self.endpoint)
        except Exception:  # pragma: no cover - endpoint not registered yet
            return "#"

    @property
    def is_active(self) -> bool:
        if not request.endpoint:
            return False
        return request.endpoint.split(".")[0] == self.endpoint.split(".")[0]


@dataclass(slots=True)
class NavGroup:
    title: str
    items: list[NavItem] = field(default_factory=list)
    admin_only: bool = False


PRIMARY_NAV: list[NavGroup] = [
    NavGroup(
        title="Overview",
        items=[
            NavItem("Dashboard", "dashboard.overview", "layout-dashboard",
                    "Live KPIs, health score and trends"),
            NavItem("Alerts", "alerts.index", "bell-ring",
                    "Prioritised risks and opportunities", badge_key="open_alerts"),
        ],
    ),
    NavGroup(
        title="Intelligence",
        items=[
            NavItem("Forecasting", "forecasting.index", "trending-up",
                    "Seasonal demand and revenue projections"),
            NavItem("Viability", "viability.index", "gauge",
                    "Business health and survival scoring"),
            NavItem("Analytics", "analytics.index", "bar-chart-3",
                    "Performance, sector and regional comparison"),
            NavItem("Simulator", "scenarios.index", "sliders-horizontal",
                    "What-if scenario planning"),
        ],
    ),
    NavGroup(
        title="Workspace",
        items=[
            NavItem("Data", "data.index", "database",
                    "Records, imports and data quality"),
            NavItem("Reports", "reports.index", "file-text",
                    "Executive PDF, Excel and CSV exports"),
            NavItem("Settings", "settings.profile", "settings",
                    "Profile, business and notifications"),
        ],
    ),
    NavGroup(
        title="Administration",
        admin_only=True,
        items=[
            NavItem("Admin console", "admin.overview", "shield-check", admin_only=True),
            NavItem("Users", "admin.users", "users", admin_only=True),
            NavItem("Businesses", "admin.businesses", "building-2", admin_only=True),
            NavItem("Seasonal factors", "admin.seasonal_factors", "calendar-days", admin_only=True),
            NavItem("Model registry", "admin.models", "cpu", admin_only=True),
            NavItem("Audit trail", "admin.audit", "scroll-text", admin_only=True),
            NavItem("System", "admin.system", "server-cog", admin_only=True),
        ],
    ),
]


def build_navigation() -> list[NavGroup]:
    """Return navigation groups visible to the current user."""
    if not current_user.is_authenticated:
        return []
    is_admin = current_user.is_admin
    visible: list[NavGroup] = []
    for group in PRIMARY_NAV:
        if group.admin_only and not is_admin:
            continue
        items = [i for i in group.items if not i.admin_only or is_admin]
        if items:
            visible.append(NavGroup(title=group.title, items=items, admin_only=group.admin_only))
    return visible
