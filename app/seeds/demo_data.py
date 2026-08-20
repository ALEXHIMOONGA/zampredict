"""Realistic demonstration data.

The generator is a small simulation of Zambian SME trading rather than a random
number source: each business has a growth trajectory, a weekly rhythm, a
month-end payroll effect, sector-specific margin behaviour, occasional supply
disruptions and genuine responses to the seasonal factor catalogue. That means
the forecasting, scoring and anomaly engines have something real to find.
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone
from typing import Any

import numpy as np
import pandas as pd

from app.extensions import db
from app.models import (
    Business,
    Dataset,
    DatasetStatus,
    ExpenseRecord,
    InventorySnapshot,
    ProductCategory,
    RecordSource,
    Region,
    RoleName,
    SalesRecord,
    Sector,
    User,
    utcnow,
)
from app.services.business_service import BusinessService
from app.services.forecasting.seasonality import SeasonalityCatalogue

DEMO_PASSWORD = "ZamPredict2026!"

# Monthly operating cost is deliberately set as a realistic share of expected
# gross profit for each business, so the seeded cohort spans the full range of
# health bands instead of everything looking profitable.
DEMO_BUSINESSES: list[dict[str, Any]] = [
    {
        "owner": {"email": "chanda.mwale@zampredict.zm", "name": "Chanda Mwale", "phone": "+260 977 214 880"},
        "name": "Mwale General Dealers",
        "trading_name": "Mwale Wholesale & Retail",
        "sector": "retail",
        "region": "lusaka",
        "city": "Lusaka",
        "employees": 11,
        "monthly_cost": 122_000,       # ≈ 73% of gross profit → comfortably profitable
        "opening_cash": 210_000,
        "base_daily_revenue": 21_500,
        "annual_growth": 0.19,
        "volatility": 0.20,
        "years": 3.0,
        "profile": "steady_growth",
    },
    {
        "owner": {"email": "naomi.banda@zampredict.zm", "name": "Naomi Banda", "phone": "+260 966 703 118"},
        "name": "Kafue Valley Agro",
        "trading_name": "Kafue Valley Agro Supplies",
        "sector": "agriculture",
        "region": "southern",
        "city": "Mazabuka",
        "employees": 8,
        "monthly_cost": 116_000,       # ≈ 85% of gross profit → thin, seasonal swings bite
        "opening_cash": 74_000,
        "base_daily_revenue": 14_200,
        "annual_growth": 0.12,
        "volatility": 0.34,
        "years": 3.0,
        "profile": "seasonal",
    },
    {
        "owner": {"email": "brian.zulu@zampredict.zm", "name": "Brian Zulu", "phone": "+260 955 442 907"},
        "name": "Zambezi Trails Lodge",
        "trading_name": "Zambezi Trails",
        "sector": "tourism",
        "region": "southern",
        "city": "Livingstone",
        "employees": 22,
        "monthly_cost": 352_000,       # ≈ 81% of gross profit; heavy fixed base off-season
        "opening_cash": 185_000,
        "base_daily_revenue": 27_800,
        "annual_growth": 0.24,
        "volatility": 0.26,
        "years": 2.6,
        "profile": "peak_season",
    },
    {
        "owner": {"email": "esther.phiri@zampredict.zm", "name": "Esther Phiri", "phone": "+260 979 330 216"},
        "name": "Chipata Fresh Foods",
        "trading_name": "Chipata Fresh",
        "sector": "hospitality",
        "region": "eastern",
        "city": "Chipata",
        "employees": 9,
        "monthly_cost": 152_000,       # > gross profit once the decline sets in → loss-making
        "opening_cash": 18_000,
        "base_daily_revenue": 9_600,
        "annual_growth": -0.05,
        "volatility": 0.30,
        "years": 2.2,
        "profile": "struggling",
    },
    {
        "owner": {"email": "kelvin.mubita@zampredict.zm", "name": "Kelvin Mubita", "phone": "+260 967 815 034"},
        "name": "Solwezi Hardware & Steel",
        "trading_name": "Solwezi Hardware",
        "sector": "construction",
        "region": "northwestern",
        "city": "Solwezi",
        "employees": 15,
        "monthly_cost": 104_000,       # ≈ 74% of gross profit, improving as the boom lands
        "opening_cash": 168_000,
        "base_daily_revenue": 19_400,
        "annual_growth": 0.31,
        "volatility": 0.24,
        "years": 2.4,
        "profile": "boom",
    },
    {
        "owner": {"email": "mutinta.hamweemba@zampredict.zm", "name": "Mutinta Hamweemba", "phone": "+260 968 221 745"},
        "name": "Copperbelt Courier Services",
        "trading_name": "CB Courier",
        "sector": "transport",
        "region": "copperbelt",
        "city": "Kitwe",
        "employees": 13,
        "monthly_cost": 118_000,       # ≈ 90% of gross profit → tight but viable
        "opening_cash": 46_000,
        "base_daily_revenue": 12_900,
        "annual_growth": 0.16,
        "volatility": 0.22,
        "years": 2.8,
        "profile": "steady_growth",
    },
]

EXPENSE_MIX = {
    "rent": 0.20, "wages": 0.42, "transport": 0.11, "utilities": 0.08,
    "marketing": 0.05, "supplies": 0.06, "maintenance": 0.04, "licences": 0.02, "other": 0.02,
}


class DemoDataGenerator:
    def __init__(self, seed: int = 20260806):
        self.random = random.Random(seed)
        self.np_random = np.random.default_rng(seed)

    # -- entry point -------------------------------------------------------
    def generate(self, *, include_admin: bool = True) -> dict[str, Any]:
        from app.repositories import ReferenceRepository, RoleRepository

        roles = RoleRepository()
        reference = ReferenceRepository()
        owner_role = roles.by_name(RoleName.OWNER.value)
        admin_role = roles.by_name(RoleName.ADMIN.value)
        service = BusinessService()

        created_users: list[User] = []
        created_businesses: list[Business] = []

        if include_admin:
            admin = self._ensure_user(
                email="admin@zampredict.zm",
                full_name="Platform Administrator",
                phone="+260 211 000 000",
                job_title="System Administrator",
                roles=[r for r in (admin_role, owner_role) if r],
            )
            created_users.append(admin)

        for spec in DEMO_BUSINESSES:
            user = self._ensure_user(
                email=spec["owner"]["email"],
                full_name=spec["owner"]["name"],
                phone=spec["owner"].get("phone"),
                job_title="Proprietor",
                roles=[owner_role] if owner_role else [],
            )
            created_users.append(user)

            sector = reference.sector_by_code(spec["sector"])
            region = reference.region_by_code(spec["region"])
            if sector is None or region is None:
                continue

            existing = next((b for b in user.businesses if b.name == spec["name"]), None)
            if existing:
                business = existing
            else:
                founded = datetime.now(timezone.utc) - timedelta(days=int(spec["years"] * 365) + 240)
                business = service.create(
                    user,
                    name=spec["name"],
                    sector_id=sector.id,
                    region_id=region.id,
                    founded_on=founded,
                    employee_count=spec["employees"],
                    monthly_operating_cost=spec["monthly_cost"],
                    opening_cash_balance=spec["opening_cash"],
                    trading_name=spec["trading_name"],
                    city=spec["city"],
                    phone=spec["owner"].get("phone"),
                    seed_catalogue=True,
                )
                db.session.flush()

            if business.sales_records.count() == 0:
                self._generate_trading_history(business, spec)
            created_businesses.append(business)

        db.session.commit()
        return {
            "users": len(created_users),
            "businesses": len(created_businesses),
            "password": DEMO_PASSWORD,
            "accounts": [
                {"email": u.email, "name": u.full_name, "admin": u.is_admin} for u in created_users
            ],
        }

    # -- users -------------------------------------------------------------
    @staticmethod
    def _ensure_user(*, email: str, full_name: str, phone: str | None, job_title: str, roles: list) -> User:
        from app.repositories import UserRepository

        repo = UserRepository()
        user = repo.by_email(email)
        if user:
            return user
        user = User(
            email=email,
            full_name=full_name,
            phone=phone,
            job_title=job_title,
            email_verified=True,
        )
        user.set_password(DEMO_PASSWORD)
        user.roles = [r for r in roles if r]
        db.session.add(user)
        db.session.flush()
        return user

    # -- trading history ---------------------------------------------------
    def _generate_trading_history(self, business: Business, spec: dict[str, Any]) -> None:
        days = int(spec["years"] * 365)
        end = date.today() - timedelta(days=1)
        start = end - timedelta(days=days - 1)
        index = pd.date_range(start, end, freq="D")

        catalogue = SeasonalityCatalogue.for_business(business)
        uplift = catalogue.uplift_series(index).to_numpy()
        labels = catalogue.labels_by_date(index)

        base = spec["base_daily_revenue"]
        growth_daily = (1 + spec["annual_growth"]) ** (1 / 365) - 1
        trend = base * np.power(1 + growth_daily, np.arange(len(index)))

        weekday_shape = self._weekday_shape(business.sector.code)
        weekday = np.array([weekday_shape[ts.dayofweek] for ts in index])

        # Month-end payroll bump, strongest on the Copperbelt.
        payroll_strength = 0.26 if business.region.code == "copperbelt" else 0.14
        day_of_month = np.array([ts.day for ts in index])
        days_in_month = np.array([ts.days_in_month for ts in index])
        payroll = 1 + payroll_strength * np.exp(-((day_of_month - (days_in_month - 2)) ** 2) / 8.0)

        noise = self.np_random.lognormal(0, spec["volatility"], size=len(index))

        revenue = trend * weekday * payroll * uplift * noise

        # Profile-specific structural behaviour.
        revenue = self._apply_profile(revenue, index, spec["profile"])

        # Closed days: Sundays for some sectors, plus occasional closures.
        closure_probability = 0.02
        closed = self.np_random.random(len(index)) < closure_probability
        if business.sector.code in {"construction", "services"}:
            closed |= np.array([ts.dayofweek == 6 for ts in index])
        revenue[closed] = 0.0

        # Supply disruptions: 1-4 events of 3-9 days at 25-60% of normal.
        for _ in range(self.random.randint(1, 4)):
            position = self.random.randint(30, max(len(index) - 20, 40))
            length = self.random.randint(3, 9)
            revenue[position : position + length] *= self.random.uniform(0.25, 0.6)

        categories = list(business.product_categories)
        if not categories:
            categories = BusinessService().seed_catalogue(business)
        weights = self._category_weights(len(categories))

        dataset = Dataset(
            business_id=business.id,
            uploaded_by_id=business.owner_id,
            filename=f"seed-{business.id}.csv",
            original_filename="Historical trading records (seeded)",
            source=RecordSource.SEED.value,
            status=DatasetStatus.COMMITTED.value,
            row_count=0,
            period_start=start,
            period_end=end,
            committed_at=utcnow(),
            notes="Generated demonstration history driven by the Zambian seasonal factor catalogue.",
        )
        db.session.add(dataset)
        db.session.flush()

        sales_rows: list[dict[str, Any]] = []
        margin_target = business.sector.typical_gross_margin
        now = utcnow()

        for position, stamp in enumerate(index):
            day_revenue = float(revenue[position])
            if day_revenue <= 0:
                continue
            day_labels = labels.get(stamp, [])
            # Allocate the day's revenue across product lines with drift.
            allocation = weights * self.np_random.dirichlet(np.ones(len(categories)) * 9)
            allocation = allocation / allocation.sum()
            for category, share in zip(categories, allocation):
                line_revenue = day_revenue * float(share)
                if line_revenue < 1:
                    continue
                unit_price = max(category.unit_price or 50.0, 1.0)
                unit_price *= self.np_random.normal(1.0, 0.035)
                quantity = max(line_revenue / unit_price, 0.0)
                margin = np.clip(
                    self.np_random.normal(margin_target, 0.045), 0.05, 0.85
                )
                cogs = line_revenue * (1 - margin)
                customers = max(int(quantity / self.random.uniform(1.2, 4.5)), 1)
                sales_rows.append(
                    {
                        "business_id": business.id,
                        "dataset_id": dataset.id,
                        "category_id": category.id,
                        "transaction_date": stamp.date(),
                        "quantity": round(float(quantity), 3),
                        "unit_price": round(float(unit_price), 2),
                        "revenue": round(float(line_revenue), 2),
                        "cost_of_goods": round(float(cogs), 2),
                        "discount": 0.0,
                        "customer_count": customers,
                        "channel": self._channel(business.sector.code),
                        "source": RecordSource.SEED.value,
                        "row_hash": f"seed-{business.id}-{stamp.date()}-{category.id}",
                        "notes": ", ".join(day_labels[:2]) or None,
                        "created_at": now,
                        "updated_at": now,
                    }
                )

        db.session.bulk_insert_mappings(SalesRecord, sales_rows)
        dataset.row_count = len(sales_rows)
        dataset.accepted_rows = len(sales_rows)

        self._generate_expenses(business, spec, index, dataset.id)
        self._generate_inventory(business, categories, revenue, index)
        db.session.flush()

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _weekday_shape(sector_code: str) -> dict[int, float]:
        shapes = {
            "retail": {0: 0.92, 1: 0.90, 2: 0.95, 3: 1.02, 4: 1.22, 5: 1.38, 6: 0.61},
            "agriculture": {0: 1.10, 1: 1.02, 2: 1.05, 3: 1.00, 4: 1.08, 5: 1.16, 6: 0.59},
            "tourism": {0: 0.86, 1: 0.84, 2: 0.90, 3: 0.98, 4: 1.28, 5: 1.42, 6: 1.12},
            "hospitality": {0: 0.82, 1: 0.85, 2: 0.92, 3: 1.05, 4: 1.34, 5: 1.46, 6: 0.96},
            "construction": {0: 1.12, 1: 1.14, 2: 1.12, 3: 1.10, 4: 1.06, 5: 0.72, 6: 0.10},
            "transport": {0: 1.14, 1: 1.08, 2: 1.06, 3: 1.06, 4: 1.20, 5: 0.96, 6: 0.60},
            "manufacturing": {0: 1.10, 1: 1.12, 2: 1.10, 3: 1.08, 4: 1.02, 5: 0.68, 6: 0.20},
            "services": {0: 1.16, 1: 1.18, 2: 1.14, 3: 1.10, 4: 0.98, 5: 0.42, 6: 0.10},
        }
        return shapes.get(sector_code, shapes["retail"])

    @staticmethod
    def _channel(sector_code: str) -> str:
        return {
            "retail": "in_store",
            "agriculture": "market",
            "tourism": "online",
            "hospitality": "in_store",
            "construction": "wholesale",
            "transport": "delivery",
        }.get(sector_code, "in_store")

    def _category_weights(self, count: int) -> np.ndarray:
        weights = self.np_random.dirichlet(np.linspace(3.5, 1.2, count))
        return weights / weights.sum()

    def _apply_profile(self, revenue: np.ndarray, index: pd.DatetimeIndex, profile: str) -> np.ndarray:
        n = len(revenue)
        if profile == "struggling":
            # Progressive erosion in the final third, plus two bad months.
            decay = np.ones(n)
            decay[int(n * 0.66):] = np.linspace(1.0, 0.63, n - int(n * 0.66))
            revenue = revenue * decay
            bad_start = int(n * 0.82)
            revenue[bad_start : bad_start + 45] *= 0.72
        elif profile == "boom":
            lift = np.ones(n)
            lift[int(n * 0.55):] = np.linspace(1.0, 1.58, n - int(n * 0.55))
            revenue = revenue * lift
        elif profile == "peak_season":
            # Smooth annual cycle peaking in the July/August dry season rather
            # than a month-boundary step: real tourism demand ramps.
            revenue = revenue * self._annual_cycle(index, peak_month=7.5, amplitude=0.46)
        elif profile == "seasonal":
            # Agriculture peaks around harvest marketing (June) with a second,
            # smaller lift at the pre-planting input window.
            revenue = revenue * self._annual_cycle(index, peak_month=6.0, amplitude=0.30)
        return revenue

    @staticmethod
    def _annual_cycle(index: pd.DatetimeIndex, *, peak_month: float, amplitude: float) -> np.ndarray:
        """A smooth sinusoidal annual multiplier centred on `peak_month`."""
        day_of_year = np.array([ts.dayofyear for ts in index], dtype=float)
        peak_day = (peak_month - 0.5) * 30.44
        phase = 2 * np.pi * (day_of_year - peak_day) / 365.25
        return 1.0 + amplitude * np.cos(phase)

    def _generate_expenses(
        self, business: Business, spec: dict[str, Any], index: pd.DatetimeIndex, dataset_id: int
    ) -> None:
        rows: list[dict[str, Any]] = []
        now = utcnow()
        months = pd.date_range(index.min(), index.max(), freq="MS")
        monthly_cost = spec["monthly_cost"]
        for position, month in enumerate(months):
            # Costs grow more slowly than revenue and jump when headcount grows.
            drift = 1 + 0.006 * position + self.np_random.normal(0, 0.03)
            for category, share in EXPENSE_MIX.items():
                amount = monthly_cost * share * drift
                if category == "marketing":
                    amount *= self.random.uniform(0.4, 1.9)
                if category == "maintenance" and self.random.random() < 0.25:
                    amount *= self.random.uniform(1.8, 3.4)
                day = min(28, self.random.randint(1, 28))
                rows.append(
                    {
                        "business_id": business.id,
                        "dataset_id": dataset_id,
                        "expense_date": month.replace(day=day).date(),
                        "category": category,
                        "description": f"{category.replace('_', ' ').title()} – {month:%B %Y}",
                        "amount": round(float(max(amount, 0)), 2),
                        "is_recurring": category in {"rent", "wages", "utilities", "licences"},
                        "source": RecordSource.SEED.value,
                        "row_hash": f"seed-exp-{business.id}-{month:%Y%m}-{category}",
                        "created_at": now,
                        "updated_at": now,
                    }
                )
        db.session.bulk_insert_mappings(ExpenseRecord, rows)

    def _generate_inventory(
        self,
        business: Business,
        categories: list[ProductCategory],
        revenue: np.ndarray,
        index: pd.DatetimeIndex,
    ) -> None:
        if business.sector.code in {"services", "transport"}:
            return
        rows: list[dict[str, Any]] = []
        now = utcnow()
        snapshot_dates = pd.date_range(index.max() - pd.Timedelta(days=180), index.max(), freq="W-MON")
        recent_daily = float(np.mean(revenue[-56:])) if len(revenue) >= 56 else float(np.mean(revenue))
        for snapshot_date in snapshot_dates:
            for category in categories:
                unit_price = max(category.unit_price or 60.0, 1.0)
                daily_units = (recent_daily / max(len(categories), 1)) / unit_price
                cover = self.random.uniform(6, 65)
                units = max(daily_units * cover, 0)
                reorder = max(daily_units * 12, 5)
                rows.append(
                    {
                        "business_id": business.id,
                        "category_id": category.id,
                        "snapshot_date": snapshot_date.date(),
                        "units_on_hand": round(float(units), 2),
                        "unit_cost": round(float(category.unit_cost or unit_price * 0.7), 2),
                        "reorder_level": round(float(reorder), 2),
                        "days_of_cover": round(float(cover), 1),
                        "created_at": now,
                        "updated_at": now,
                    }
                )
        db.session.bulk_insert_mappings(InventorySnapshot, rows)
