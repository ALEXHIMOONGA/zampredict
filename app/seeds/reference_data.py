"""Canonical reference data: roles, permissions, sectors, regions, seasonal factors.

The seasonal factor catalogue is the substantive contribution of this platform.
Dates follow the recognised annual windows for each event; impact multipliers
and confidence levels are calibrated estimates for SME trading in the affected
province, and every one of them is editable from the admin console.
"""

from __future__ import annotations

from app.extensions import db
from app.models import (
    Permission,
    Region,
    Role,
    RoleName,
    Sector,
    SeasonalFactor,
    SeasonalFactorType,
    SystemSetting,
)

# ---------------------------------------------------------------------------
# Access control
# ---------------------------------------------------------------------------

PERMISSIONS: list[tuple[str, str, str]] = [
    ("business.view", "View business data", "business"),
    ("business.manage", "Create and edit businesses", "business"),
    ("data.import", "Import datasets", "data"),
    ("data.delete", "Delete records and datasets", "data"),
    ("forecast.run", "Generate forecasts", "analytics"),
    ("model.train", "Train machine learning models", "analytics"),
    ("scenario.run", "Run what-if scenarios", "analytics"),
    ("report.generate", "Generate reports", "reporting"),
    ("alert.manage", "Acknowledge and resolve alerts", "alerts"),
    ("admin.users", "Administer users", "admin"),
    ("admin.platform", "Administer platform settings", "admin"),
    ("admin.audit", "Read the audit trail", "admin"),
]

ROLE_MATRIX: dict[str, tuple[str, str, list[str]]] = {
    RoleName.OWNER.value: (
        "Business owner",
        "Full control of their own businesses and analytics.",
        [
            "business.view", "business.manage", "data.import", "data.delete",
            "forecast.run", "model.train", "scenario.run", "report.generate", "alert.manage",
        ],
    ),
    RoleName.ANALYST.value: (
        "Analyst",
        "Can run analytics and reporting but cannot delete records.",
        ["business.view", "data.import", "forecast.run", "model.train", "scenario.run",
         "report.generate", "alert.manage"],
    ),
    RoleName.SUPPORT.value: (
        "Support",
        "Read-only visibility for assisting users.",
        ["business.view", "admin.audit"],
    ),
    RoleName.ADMIN.value: (
        "Administrator",
        "Unrestricted platform administration.",
        [code for code, _, _ in PERMISSIONS],
    ),
}

# ---------------------------------------------------------------------------
# Sectors
# ---------------------------------------------------------------------------

SECTORS: list[dict] = [
    {
        "code": "retail", "name": "Retail & trading", "icon": "store", "sort_order": 10,
        "typical_gross_margin": 0.26, "typical_inventory_turnover": 9.0,
        "typical_expense_ratio": 0.58, "seasonality_strength": 0.42,
        "description": "General dealers, grocery shops, hardware, market traders and kiosks.",
    },
    {
        "code": "agriculture", "name": "Agriculture & agro-processing", "icon": "wheat", "sort_order": 20,
        "typical_gross_margin": 0.32, "typical_inventory_turnover": 4.0,
        "typical_expense_ratio": 0.55, "seasonality_strength": 0.78,
        "description": "Crop farming, poultry, aggregation, milling and agro-inputs.",
    },
    {
        "code": "tourism", "name": "Tourism & hospitality services", "icon": "palmtree", "sort_order": 30,
        "typical_gross_margin": 0.52, "typical_inventory_turnover": 12.0,
        "typical_expense_ratio": 0.62, "seasonality_strength": 0.66,
        "description": "Lodges, guesthouses, tour operators, transfers and curio trading.",
    },
    {
        "code": "manufacturing", "name": "Manufacturing", "icon": "factory", "sort_order": 40,
        "typical_gross_margin": 0.29, "typical_inventory_turnover": 6.0,
        "typical_expense_ratio": 0.60, "seasonality_strength": 0.28,
        "description": "Light manufacturing, fabrication, packaging and assembly.",
    },
    {
        "code": "services", "name": "Professional & technical services", "icon": "briefcase", "sort_order": 50,
        "typical_gross_margin": 0.58, "typical_inventory_turnover": 0.0,
        "typical_expense_ratio": 0.64, "seasonality_strength": 0.22,
        "description": "Consulting, ICT, accounting, training and maintenance contracts.",
    },
    {
        "code": "transport", "name": "Transport & logistics", "icon": "truck", "sort_order": 60,
        "typical_gross_margin": 0.34, "typical_inventory_turnover": 0.0,
        "typical_expense_ratio": 0.66, "seasonality_strength": 0.40,
        "description": "Passenger transport, freight haulage, courier and delivery services.",
    },
    {
        "code": "hospitality", "name": "Food & beverage", "icon": "utensils", "sort_order": 70,
        "typical_gross_margin": 0.48, "typical_inventory_turnover": 24.0,
        "typical_expense_ratio": 0.63, "seasonality_strength": 0.46,
        "description": "Restaurants, take-aways, bars, catering and events.",
    },
    {
        "code": "construction", "name": "Construction & building supply", "icon": "hard-hat", "sort_order": 80,
        "typical_gross_margin": 0.24, "typical_inventory_turnover": 5.0,
        "typical_expense_ratio": 0.61, "seasonality_strength": 0.52,
        "description": "Contracting, building materials, plant hire and finishing trades.",
    },
]

# ---------------------------------------------------------------------------
# Regions (Zambia's ten provinces)
# ---------------------------------------------------------------------------

REGIONS: list[dict] = [
    {"code": "lusaka", "name": "Lusaka", "province": "Lusaka", "capital": "Lusaka",
     "population": 3360000, "latitude": -15.3875, "longitude": 28.3228,
     "economic_notes": "Largest urban market, highest formal employment and retail density."},
    {"code": "copperbelt", "name": "Copperbelt", "province": "Copperbelt", "capital": "Ndola",
     "population": 2670000, "latitude": -12.9587, "longitude": 28.6366,
     "economic_notes": "Mining-linked economy; SME demand tracks the copper cycle and mine payrolls."},
    {"code": "southern", "name": "Southern", "province": "Southern", "capital": "Choma",
     "population": 1990000, "latitude": -16.8060, "longitude": 26.9800,
     "economic_notes": "Livestock, maize and the Livingstone tourism corridor."},
    {"code": "eastern", "name": "Eastern", "province": "Eastern", "capital": "Chipata",
     "population": 1970000, "latitude": -13.6333, "longitude": 32.6500,
     "economic_notes": "Cotton, groundnuts and tobacco; strong Ncwala and Kulamba ceremony trade."},
    {"code": "central", "name": "Central", "province": "Central", "capital": "Kabwe",
     "population": 1690000, "latitude": -14.4469, "longitude": 28.4464,
     "economic_notes": "Commercial farming belt with corridor transport trade."},
    {"code": "northern", "name": "Northern", "province": "Northern", "capital": "Kasama",
     "population": 1360000, "latitude": -10.2129, "longitude": 31.1808,
     "economic_notes": "Smallholder agriculture, fisheries and cross-border trade."},
    {"code": "luapula", "name": "Luapula", "province": "Luapula", "capital": "Mansa",
     "population": 1290000, "latitude": -11.1990, "longitude": 28.8940,
     "economic_notes": "Fisheries, cassava and the Mutomboko ceremony economy."},
    {"code": "northwestern", "name": "North-Western", "province": "North-Western", "capital": "Solwezi",
     "population": 1030000, "latitude": -12.1687, "longitude": 26.3891,
     "economic_notes": "New-mine boom towns; rapid SME formation around Solwezi and Kalumbila."},
    {"code": "western", "name": "Western", "province": "Western", "capital": "Mongu",
     "population": 1030000, "latitude": -15.2540, "longitude": 23.1276,
     "economic_notes": "Floodplain economy; Kuomboka is the dominant annual trading event."},
    {"code": "muchinga", "name": "Muchinga", "province": "Muchinga", "capital": "Chinsali",
     "population": 1000000, "latitude": -10.5490, "longitude": 32.0700,
     "economic_notes": "Great North Road corridor trade and smallholder agriculture."},
]

# ---------------------------------------------------------------------------
# Seasonal factors
# ---------------------------------------------------------------------------

SEASONAL_FACTORS: list[dict] = [
    # --- Traditional ceremonies -------------------------------------------
    {
        "name": "Kuomboka Ceremony", "factor_type": SeasonalFactorType.CEREMONY.value,
        "start_month": 4, "start_day": 1, "end_month": 4, "end_day": 30,
        "region_code": "western", "impact_multiplier": 2.05, "confidence": 0.86,
        "lead_days": 14, "lag_days": 5,
        "description": (
            "The Lozi royal migration from the Barotse floodplain to Limulunga. Draws tens of "
            "thousands of visitors to Mongu and lifts accommodation, food, transport and curio "
            "trade sharply across Western Province."
        ),
        "source": "Barotse Royal Establishment annual calendar",
    },
    {
        "name": "Ncwala Ceremony", "factor_type": SeasonalFactorType.CEREMONY.value,
        "start_month": 2, "start_day": 20, "end_month": 2, "end_day": 28,
        "region_code": "eastern", "impact_multiplier": 1.72, "confidence": 0.84,
        "lead_days": 10, "lag_days": 4,
        "description": (
            "Ngoni first-fruits ceremony at Mtenguleni. Concentrated demand for food, beverages, "
            "regalia and transport across Chipata and the surrounding districts."
        ),
        "source": "Ngoni Paramount Chieftaincy calendar",
    },
    {
        "name": "Likumbi Lya Mize", "factor_type": SeasonalFactorType.CEREMONY.value,
        "start_month": 8, "start_day": 1, "end_month": 8, "end_day": 15,
        "region_code": "northwestern", "impact_multiplier": 1.68, "confidence": 0.80,
        "lead_days": 10, "lag_days": 4,
        "description": (
            "Luvale cultural ceremony at Mize in Zambezi District, with makishi masquerades. "
            "Lifts hospitality, transport and craft trade in North-Western Province."
        ),
    },
    {
        "name": "Mutomboko Ceremony", "factor_type": SeasonalFactorType.CEREMONY.value,
        "start_month": 7, "start_day": 25, "end_month": 7, "end_day": 31,
        "region_code": "luapula", "impact_multiplier": 1.62, "confidence": 0.80,
        "lead_days": 10, "lag_days": 3,
        "description": (
            "Lunda ceremony at Mwansabombwe commemorating the crossing of the Luapula. Strong "
            "food, beverage and lodging demand across Luapula."
        ),
    },
    {
        "name": "Kulamba Ceremony", "factor_type": SeasonalFactorType.CEREMONY.value,
        "start_month": 8, "start_day": 24, "end_month": 8, "end_day": 31,
        "region_code": "eastern", "impact_multiplier": 1.55, "confidence": 0.78,
        "lead_days": 9, "lag_days": 3,
        "description": (
            "Chewa ceremony at Mkaika honouring Kalonga Gawa Undi, drawing attendance from Zambia, "
            "Malawi and Mozambique."
        ),
    },
    {
        "name": "Shimunenga Ceremony", "factor_type": SeasonalFactorType.CEREMONY.value,
        "start_month": 9, "start_day": 25, "end_month": 10, "end_day": 5,
        "region_code": "southern", "impact_multiplier": 1.42, "confidence": 0.72,
        "lead_days": 7, "lag_days": 3,
        "description": "Ila ceremony at Maala in Namwala, with major cattle movement and trading.",
    },
    {
        "name": "Umutomboko Lwiindi Gonde", "factor_type": SeasonalFactorType.CEREMONY.value,
        "start_month": 7, "start_day": 1, "end_month": 7, "end_day": 10,
        "region_code": "southern", "impact_multiplier": 1.35, "confidence": 0.68,
        "lead_days": 7, "lag_days": 2,
        "description": "Tonga Lwiindi Gonde ceremony near Monze; regional trade and travel uplift.",
    },
    {
        "name": "Ukusefya Pa Ng'wena", "factor_type": SeasonalFactorType.CEREMONY.value,
        "start_month": 8, "start_day": 10, "end_month": 8, "end_day": 20,
        "region_code": "northern", "impact_multiplier": 1.45, "confidence": 0.74,
        "lead_days": 8, "lag_days": 3,
        "description": "Bemba ceremony at Mungwi commemorating the arrival of the Bemba people.",
    },

    # --- National holidays --------------------------------------------------
    {
        "name": "New Year Trading", "factor_type": SeasonalFactorType.HOLIDAY.value,
        "start_month": 1, "start_day": 1, "end_month": 1, "end_day": 3,
        "region_code": "national", "impact_multiplier": 1.35, "confidence": 0.88,
        "lead_days": 2, "lag_days": 2,
        "description": "New Year celebrations, followed by a sharp January slowdown.",
    },
    {
        "name": "January Contraction", "factor_type": SeasonalFactorType.ECONOMIC.value,
        "start_month": 1, "start_day": 6, "end_month": 1, "end_day": 28,
        "region_code": "national", "impact_multiplier": 0.74, "confidence": 0.85,
        "lead_days": 2, "lag_days": 4,
        "description": (
            "Post-festive contraction. Household cash is depleted by December spending and "
            "school fees, producing the weakest trading month of the Zambian retail year."
        ),
    },
    {
        "name": "Youth Day", "factor_type": SeasonalFactorType.HOLIDAY.value,
        "start_month": 3, "start_day": 12, "end_month": 3, "end_day": 12,
        "region_code": "national", "impact_multiplier": 1.22, "confidence": 0.80,
        "lead_days": 2, "lag_days": 1,
        "description": "National youth day; increased leisure, transport and food spending.",
    },
    {
        "name": "Easter Weekend", "factor_type": SeasonalFactorType.HOLIDAY.value,
        "start_month": 4, "start_day": 5, "end_month": 4, "end_day": 12,
        "region_code": "national", "impact_multiplier": 1.48, "confidence": 0.76,
        "lead_days": 5, "lag_days": 2,
        "description": (
            "Easter travel and family gatherings. The window is approximate because Easter moves; "
            "the platform applies a widened shoulder to absorb the shift."
        ),
    },
    {
        "name": "Labour Day", "factor_type": SeasonalFactorType.HOLIDAY.value,
        "start_month": 5, "start_day": 1, "end_month": 5, "end_day": 1,
        "region_code": "national", "impact_multiplier": 1.18, "confidence": 0.78,
        "lead_days": 2, "lag_days": 1,
        "description": "Public holiday with elevated food, beverage and transport demand.",
    },
    {
        "name": "Africa Freedom Day", "factor_type": SeasonalFactorType.HOLIDAY.value,
        "start_month": 5, "start_day": 25, "end_month": 5, "end_day": 25,
        "region_code": "national", "impact_multiplier": 1.15, "confidence": 0.74,
        "lead_days": 2, "lag_days": 1,
        "description": "Public holiday; moderate leisure spending uplift.",
    },
    {
        "name": "Heroes & Unity Days", "factor_type": SeasonalFactorType.HOLIDAY.value,
        "start_month": 7, "start_day": 1, "end_month": 7, "end_day": 7,
        "region_code": "national", "impact_multiplier": 1.34, "confidence": 0.80,
        "lead_days": 3, "lag_days": 2,
        "description": "First-week-of-July long weekend; travel, hospitality and retail uplift.",
    },
    {
        "name": "Farmers' Day", "factor_type": SeasonalFactorType.HOLIDAY.value,
        "start_month": 8, "start_day": 1, "end_month": 8, "end_day": 7,
        "region_code": "national", "impact_multiplier": 1.26, "confidence": 0.76,
        "lead_days": 4, "lag_days": 2,
        "description": "Agricultural show season and Farmers' Day; input and equipment trade.",
    },
    {
        "name": "Independence Day", "factor_type": SeasonalFactorType.HOLIDAY.value,
        "start_month": 10, "start_day": 22, "end_month": 10, "end_day": 25,
        "region_code": "national", "impact_multiplier": 1.52, "confidence": 0.86,
        "lead_days": 4, "lag_days": 2,
        "description": "Independence celebrations; strong food, beverage and hospitality demand.",
    },
    {
        "name": "Festive Season", "factor_type": SeasonalFactorType.HOLIDAY.value,
        "start_month": 12, "start_day": 10, "end_month": 12, "end_day": 31,
        "region_code": "national", "impact_multiplier": 2.15, "confidence": 0.92,
        "lead_days": 12, "lag_days": 2,
        "description": (
            "The single largest demand event of the Zambian retail year. Salaries, bonuses and "
            "remittances converge; volumes routinely double in retail and food service."
        ),
    },

    # --- Agricultural cycle ---------------------------------------------------
    {
        "name": "Planting Season Squeeze", "factor_type": SeasonalFactorType.AGRICULTURAL.value,
        "start_month": 11, "start_day": 1, "end_month": 12, "end_day": 5,
        "region_code": "national", "impact_multiplier": 0.82, "confidence": 0.80,
        "lead_days": 5, "lag_days": 5,
        "description": (
            "Rural household cash is committed to seed, fertiliser and labour, compressing "
            "discretionary spending until the festive period."
        ),
    },
    {
        "name": "Harvest Marketing Season", "factor_type": SeasonalFactorType.AGRICULTURAL.value,
        "start_month": 5, "start_day": 1, "end_month": 7, "end_day": 15,
        "region_code": "national", "impact_multiplier": 1.44, "confidence": 0.84,
        "lead_days": 10, "lag_days": 10,
        "description": (
            "Crop sales to the Food Reserve Agency and private buyers inject cash into rural "
            "economies; the strongest rural trading window of the year."
        ),
    },
    {
        "name": "Lean Season", "factor_type": SeasonalFactorType.AGRICULTURAL.value,
        "start_month": 1, "start_day": 15, "end_month": 3, "end_day": 15,
        "region_code": "national", "impact_multiplier": 0.86, "confidence": 0.78,
        "lead_days": 7, "lag_days": 7,
        "description": (
            "Pre-harvest hunger period. Rural purchasing power is at its lowest and staple food "
            "prices are at their highest."
        ),
    },
    {
        "name": "Agricultural Input Window", "factor_type": SeasonalFactorType.AGRICULTURAL.value,
        "start_month": 9, "start_day": 15, "end_month": 11, "end_day": 15,
        "region_code": "national", "sector_code": "agriculture", "impact_multiplier": 1.85,
        "confidence": 0.82, "lead_days": 10, "lag_days": 7,
        "description": "Peak demand for seed, fertiliser, chemicals and equipment ahead of the rains.",
    },

    # --- School calendar --------------------------------------------------------
    {
        "name": "School Term 1 Opening", "factor_type": SeasonalFactorType.SCHOOL.value,
        "start_month": 1, "start_day": 8, "end_month": 1, "end_day": 20,
        "region_code": "national", "impact_multiplier": 1.28, "confidence": 0.80,
        "lead_days": 7, "lag_days": 3,
        "description": "Uniforms, stationery and boarding supplies, offset by depleted household cash.",
    },
    {
        "name": "School Term 2 Opening", "factor_type": SeasonalFactorType.SCHOOL.value,
        "start_month": 5, "start_day": 5, "end_month": 5, "end_day": 15,
        "region_code": "national", "impact_multiplier": 1.20, "confidence": 0.76,
        "lead_days": 5, "lag_days": 3,
        "description": "Second-term restocking of school supplies.",
    },
    {
        "name": "School Term 3 Opening", "factor_type": SeasonalFactorType.SCHOOL.value,
        "start_month": 9, "start_day": 5, "end_month": 9, "end_day": 15,
        "region_code": "national", "impact_multiplier": 1.20, "confidence": 0.76,
        "lead_days": 5, "lag_days": 3,
        "description": "Third-term restocking of school supplies.",
    },

    # --- Sector & region specific ------------------------------------------------
    {
        "name": "Victoria Falls Peak Season", "factor_type": SeasonalFactorType.ECONOMIC.value,
        "start_month": 6, "start_day": 1, "end_month": 9, "end_day": 15,
        "region_code": "southern", "sector_code": "tourism", "impact_multiplier": 1.92,
        "confidence": 0.88, "lead_days": 14, "lag_days": 14,
        "description": (
            "Dry-season international arrivals to Livingstone. Occupancy, transfers and activity "
            "bookings peak; rates hold firm through the window."
        ),
    },
    {
        "name": "Mining Payroll Cycle", "factor_type": SeasonalFactorType.ECONOMIC.value,
        "start_month": 1, "start_day": 25, "end_month": 2, "end_day": 2,
        "region_code": "copperbelt", "impact_multiplier": 1.30, "confidence": 0.72,
        "lead_days": 1, "lag_days": 2,
        "description": (
            "Month-end mine payroll disbursement produces a pronounced spending spike across "
            "Copperbelt retail and hospitality. The pattern repeats every month."
        ),
    },
    {
        "name": "Solwezi Mine Expansion Demand", "factor_type": SeasonalFactorType.ECONOMIC.value,
        "start_month": 3, "start_day": 1, "end_month": 10, "end_day": 31,
        "region_code": "northwestern", "impact_multiplier": 1.22, "confidence": 0.62,
        "lead_days": 10, "lag_days": 10,
        "description": "Sustained contractor and workforce demand around North-Western mining operations.",
    },
    {
        "name": "Rainy Season Construction Slowdown", "factor_type": SeasonalFactorType.ECONOMIC.value,
        "start_month": 12, "start_day": 1, "end_month": 3, "end_day": 20,
        "region_code": "national", "sector_code": "construction", "impact_multiplier": 0.72,
        "confidence": 0.80, "lead_days": 7, "lag_days": 10,
        "description": "Site access and curing conditions curtail building activity during the rains.",
    },
]

# ---------------------------------------------------------------------------
# System settings
# ---------------------------------------------------------------------------

SETTINGS: list[dict] = [
    {"key": "platform.name", "value": "ZamPredict", "value_type": "string", "group": "branding",
     "label": "Platform name", "description": "Shown in the header, emails and report footers."},
    {"key": "forecast.default_horizon", "value": "90", "value_type": "int", "group": "analytics",
     "label": "Default forecast horizon (days)",
     "description": "Applied when a user does not choose a horizon."},
    {"key": "forecast.min_history_days", "value": "30", "value_type": "int", "group": "analytics",
     "label": "Minimum history for forecasting",
     "description": "Days of trading history required before a forecast can be produced."},
    {"key": "alerts.retention_days", "value": "21", "value_type": "int", "group": "alerts",
     "label": "Alert retention (days)",
     "description": "How long an unresolved alert stays open before it expires."},
    {"key": "models.retrain_interval_days", "value": "7", "value_type": "int", "group": "analytics",
     "label": "Model retraining interval (days)",
     "description": "How often the platform recommends retraining an active model."},
    {"key": "anomaly.contamination", "value": "0.045", "value_type": "float", "group": "analytics",
     "label": "Anomaly contamination rate",
     "description": "Expected proportion of anomalous trading days used by the Isolation Forest."},
    {"key": "security.session_timeout_minutes", "value": "45", "value_type": "int", "group": "security",
     "label": "Idle session timeout (minutes)",
     "description": "Users are signed out automatically after this period of inactivity."},
]


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------


def seed_permissions_and_roles() -> dict[str, Role]:
    existing = {p.code: p for p in db.session.query(Permission).all()}
    for code, name, group in PERMISSIONS:
        if code not in existing:
            permission = Permission(code=code, name=name, group=group)
            db.session.add(permission)
            existing[code] = permission
    db.session.flush()

    roles: dict[str, Role] = {r.name: r for r in db.session.query(Role).all()}
    for name, (label, description, codes) in ROLE_MATRIX.items():
        role = roles.get(name)
        if role is None:
            role = Role(name=name, label=label, description=description, is_system=True)
            db.session.add(role)
            roles[name] = role
        role.label = label
        role.description = description
        role.permissions = [existing[c] for c in codes if c in existing]
    db.session.flush()
    return roles


def seed_sectors() -> dict[str, Sector]:
    existing = {s.code: s for s in db.session.query(Sector).all()}
    for payload in SECTORS:
        sector = existing.get(payload["code"])
        if sector is None:
            sector = Sector(**payload)
            db.session.add(sector)
            existing[payload["code"]] = sector
        else:
            for key, value in payload.items():
                setattr(sector, key, value)
    db.session.flush()
    return existing


def seed_regions() -> dict[str, Region]:
    existing = {r.code: r for r in db.session.query(Region).all()}
    for payload in REGIONS:
        region = existing.get(payload["code"])
        if region is None:
            region = Region(**payload)
            db.session.add(region)
            existing[payload["code"]] = region
        else:
            for key, value in payload.items():
                setattr(region, key, value)
    db.session.flush()
    return existing


def seed_seasonal_factors(*, replace: bool = False) -> int:
    if replace:
        db.session.query(SeasonalFactor).delete()
        db.session.flush()
    existing = {(f.name, f.region_code): f for f in db.session.query(SeasonalFactor).all()}
    created = 0
    for payload in SEASONAL_FACTORS:
        key = (payload["name"], payload.get("region_code", "national"))
        factor = existing.get(key)
        if factor is None:
            db.session.add(SeasonalFactor(**payload))
            created += 1
        else:
            for attribute, value in payload.items():
                setattr(factor, attribute, value)
    db.session.flush()
    return created


def seed_settings() -> int:
    existing = {s.key for s in db.session.query(SystemSetting).all()}
    created = 0
    for payload in SETTINGS:
        if payload["key"] not in existing:
            db.session.add(SystemSetting(**payload))
            created += 1
    db.session.flush()
    return created


def seed_all(*, replace_factors: bool = False) -> dict[str, int]:
    roles = seed_permissions_and_roles()
    sectors = seed_sectors()
    regions = seed_regions()
    factors = seed_seasonal_factors(replace=replace_factors)
    settings = seed_settings()
    db.session.commit()
    return {
        "roles": len(roles),
        "permissions": len(PERMISSIONS),
        "sectors": len(sectors),
        "regions": len(regions),
        "seasonal_factors_created": factors,
        "seasonal_factors_total": len(SEASONAL_FACTORS),
        "settings_created": settings,
    }
