"""The pricing catalogue and the feature matrix.

Everything the paywall knows lives in this one module. Views, templates, the
API and the simple UI all read from here, so changing a limit or a price is a
single-line edit and cannot drift between the button that is hidden and the
route that is guarded.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.models.base import BillingCycle, PlanTier


@dataclass(frozen=True)
class Feature:
    """One gated capability."""

    key: str
    name: str
    description: str
    # Plain-language sentence shown on the paywall. Written for a shop owner,
    # not a developer — no jargon, no feature-flag names.
    upgrade_pitch: str


FEATURES: dict[str, Feature] = {
    f.key: f
    for f in (
        Feature(
            "unlimited_businesses",
            "More than one business",
            "Track several businesses from one account.",
            "The free plan covers one business. Upgrade to add more.",
        ),
        Feature(
            "excel_import",
            "Excel file import",
            "Upload .xlsx and .xls workbooks as well as CSV.",
            "Free accounts can upload CSV files. Upgrade to upload Excel files too.",
        ),
        Feature(
            "extended_forecast",
            "Long-range forecasts",
            "Forecast 90, 180 or 365 days ahead instead of 30.",
            "Free accounts see the next 30 days. Upgrade to look up to a year ahead.",
        ),
        Feature(
            "ml_models",
            "Machine-learning models",
            "Demand prediction, survival modelling and anomaly detection.",
            "Upgrade to let ZamPredict learn your business and predict demand.",
        ),
        Feature(
            "viability_scoring",
            "Business health score",
            "The eight-part explainable viability assessment.",
            "Upgrade to get your full business health score and what drives it.",
        ),
        Feature(
            "simulator",
            "What-if simulator",
            "Test price, cost and volume changes before you make them.",
            "Upgrade to test decisions safely before you make them.",
        ),
        Feature(
            "benchmarking",
            "Sector benchmarking",
            "Compare your business against others in your sector and province.",
            "Upgrade to see how you compare with similar businesses.",
        ),
        Feature(
            "reports",
            "PDF and Excel reports",
            "Download branded reports for banks, investors and your own records.",
            "Upgrade to download professional PDF and Excel reports.",
        ),
        Feature(
            "all_alerts",
            "Unlimited alerts",
            "Every alert rule, not just the three most urgent.",
            "Free accounts see your three most urgent alerts. Upgrade to see them all.",
        ),
        Feature(
            "seasonality",
            "Zambian seasonality analysis",
            "How harvest, holidays and school terms move your sales.",
            "Upgrade to see how Zambian seasons affect your sales.",
        ),
        Feature(
            "api_access",
            "API access",
            "Programmatic access to your data and forecasts.",
            "Upgrade for API access.",
        ),
        Feature(
            "data_export",
            "Full data export",
            "Export your complete transaction history.",
            "Upgrade to export your full history.",
        ),
        Feature(
            "full_history",
            "Your whole trading history",
            "Analyse every record you have ever entered, not just recent months.",
            "Free accounts look at the last 90 days. Upgrade to analyse your "
            "whole history — every record you have entered is still saved.",
        ),
        Feature(
            "advanced_kpis",
            "The full set of measures",
            "Cash runway, demand trend, forecast accuracy, inventory health "
            "and the rest of the twelve headline measures.",
            "Free accounts see your four core figures. Upgrade for cash "
            "runway, demand trend, forecast accuracy and eight more.",
        ),
        Feature(
            "advanced_charts",
            "The full chart set",
            "Product mix, expense breakdown, trading-day profile, score "
            "history and the dimension radar.",
            "Free accounts get your sales trend and monthly performance. "
            "Upgrade for product mix, expenses, trading-day patterns and more.",
        ),
        Feature(
            "confidence_band",
            "Forecast confidence range",
            "The upper and lower band around every forecast.",
            "Free forecasts show a single line. Upgrade to see the best and "
            "worst case around it.",
        ),
        Feature(
            "email_notifications",
            "Email alerts and the weekly digest",
            "Alerts and a weekly summary delivered to your inbox.",
            "Upgrade to get alerts and a weekly summary by email.",
        ),
        Feature(
            "large_imports",
            "Large file imports",
            "Import files of any size in one go.",
            "Free accounts can import 1,000 rows at a time. Upgrade to bring "
            "in your whole book in one file.",
        ),
    )
}


@dataclass(frozen=True)
class PlanDefinition:
    """What a tier costs and what it unlocks."""

    tier: PlanTier
    code: str
    name: str
    tagline: str
    monthly_price: float
    annual_price: float
    features: frozenset[str]
    max_businesses: int          # -1 means unlimited
    max_alerts: int              # -1 means unlimited
    max_forecast_horizon: int    # days
    history_retention_days: int  # -1 means forever

    # How far back analytics may look. Distinct from retention: records are
    # never deleted, but a free account only *analyses* a recent window. This
    # is the main reason to upgrade that costs the user nothing to try — the
    # moment they pay, their whole history appears.
    analytics_window_days: int   # -1 means everything
    max_import_rows: int         # -1 means unlimited, per file
    max_kpi_cards: int           # -1 means all of them
    highlights: tuple[str, ...] = field(default_factory=tuple)

    def allows(self, feature_key: str) -> bool:
        return feature_key in self.features

    def price_for(self, cycle: BillingCycle | str) -> float:
        cycle = BillingCycle.coerce(cycle, BillingCycle.MONTHLY)
        return self.annual_price if cycle is BillingCycle.ANNUAL else self.monthly_price


ALL_FEATURES = frozenset(FEATURES)

FREE_FEATURES = frozenset()

FREE_PLAN = PlanDefinition(
    tier=PlanTier.FREE,
    code="free",
    name="Free",
    tagline="Everything you need to keep records and see where you stand.",
    monthly_price=0.0,
    annual_price=0.0,
    features=FREE_FEATURES,
    max_businesses=1,
    max_alerts=3,
    max_forecast_horizon=30,
    history_retention_days=-1,
    analytics_window_days=90,
    max_import_rows=1_000,
    max_kpi_cards=4,
    highlights=(
        "One business",
        "Type in sales or upload a CSV file (up to 1,000 rows at a time)",
        "Your four core figures: revenue, gross profit, expenses, net profit",
        "Sales trend and monthly performance charts",
        "A simple 30-day sales forecast",
        "Your three most urgent alerts",
        "The last 90 days are analysed",
        "Your data is kept forever — nothing is ever deleted",
    ),
)

PRO_PLAN = PlanDefinition(
    tier=PlanTier.PRO,
    code="pro",
    name="Pro",
    tagline="The full predictive platform, for businesses that plan ahead.",
    monthly_price=150.0,
    annual_price=1500.0,
    features=ALL_FEATURES,
    max_businesses=-1,
    max_alerts=-1,
    max_forecast_horizon=365,
    history_retention_days=-1,
    analytics_window_days=-1,
    max_import_rows=-1,
    max_kpi_cards=-1,
    highlights=(
        "Unlimited businesses",
        "Upload CSV and Excel files",
        "Forecasts up to one year ahead",
        "Machine-learning demand prediction",
        "Your full business health score, explained",
        "The what-if simulator",
        "Compare yourself against your sector",
        "PDF and Excel reports",
        "Every alert, as it happens",
        "Zambian seasonality analysis",
        "Your whole trading history analysed, however far back it goes",
        "All twelve headline measures and every chart",
        "Alerts and a weekly summary by email",
    ),
)

# A trial is Pro with a clock on it — deliberately the same object graph so
# there is no way for trial behaviour to diverge from what the user is buying.
TRIAL_PLAN = PlanDefinition(
    tier=PlanTier.TRIAL,
    code="trial",
    name="Free trial",
    tagline="Everything in Pro, free for 14 days. No card, no phone number.",
    monthly_price=0.0,
    annual_price=0.0,
    features=ALL_FEATURES,
    max_businesses=-1,
    max_alerts=-1,
    max_forecast_horizon=365,
    history_retention_days=-1,
    analytics_window_days=-1,
    max_import_rows=-1,
    max_kpi_cards=-1,
    highlights=PRO_PLAN.highlights,
)

PLANS: dict[PlanTier, PlanDefinition] = {
    PlanTier.FREE: FREE_PLAN,
    PlanTier.PRO: PRO_PLAN,
    PlanTier.TRIAL: TRIAL_PLAN,
}

TRIAL_DAYS = 14

# Displayed on the pricing page so the annual saving is explicit rather than
# something the user has to work out.
ANNUAL_MONTHS_FREE = round(
    (PRO_PLAN.monthly_price * 12 - PRO_PLAN.annual_price) / PRO_PLAN.monthly_price
)


def plan_for(tier: PlanTier | str) -> PlanDefinition:
    """Resolve a tier to its definition, defaulting to free."""
    tier = PlanTier.coerce(tier, PlanTier.FREE)
    return PLANS.get(tier, FREE_PLAN)


def feature(key: str) -> Feature | None:
    return FEATURES.get(key)


def upgrade_pitch(key: str) -> str:
    entry = FEATURES.get(key)
    return entry.upgrade_pitch if entry else "This is a Pro feature. Upgrade to unlock it."


def comparison_rows() -> list[dict]:
    """Feature-by-feature table for the pricing page."""
    rows = [
        {"label": "Businesses you can track", "free": "1", "pro": "Unlimited"},
        {"label": "Type in sales by hand", "free": True, "pro": True},
        {"label": "Upload CSV files", "free": True, "pro": True},
        {"label": "Upload Excel files", "free": False, "pro": True},
        {"label": "Headline measures on the dashboard", "free": "4 core figures", "pro": "All 12"},
        {"label": "Dashboard charts", "free": "Sales trend, monthly", "pro": "All charts"},
        {"label": "History analysed", "free": "Last 90 days", "pro": "Everything"},
        {"label": "Your records are kept", "free": "Forever", "pro": "Forever"},
        {"label": "Rows per uploaded file", "free": "1,000", "pro": "Unlimited"},
        {"label": "Sales forecast", "free": "30 days", "pro": "Up to 365 days"},
        {"label": "Forecast confidence range", "free": False, "pro": True},
        {"label": "Machine-learning demand model", "free": False, "pro": True},
        {"label": "Business health score", "free": False, "pro": True},
        {"label": "What-if simulator", "free": False, "pro": True},
        {"label": "Sector benchmarking", "free": False, "pro": True},
        {"label": "Zambian seasonality analysis", "free": False, "pro": True},
        {"label": "Alerts", "free": "3 most urgent", "pro": "All alerts"},
        {"label": "Alerts and weekly summary by email", "free": False, "pro": True},
        {"label": "PDF and Excel reports", "free": False, "pro": True},
        {"label": "Full data export", "free": False, "pro": True},
        {"label": "API access", "free": False, "pro": True},
    ]
    return rows
