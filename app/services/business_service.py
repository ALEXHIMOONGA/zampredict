"""Business lifecycle: creation, active-business resolution, profile updates."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from flask import session

from app.extensions import db
from app.models import Business, ProductCategory, Region
from app.repositories import BusinessRepository, ReferenceRepository
from app.services.audit_service import AuditService
from app.utils.errors import ConflictError, NotFoundError, ValidationError

ACTIVE_BUSINESS_KEY = "active_business_id"

DEFAULT_CATEGORY_TEMPLATES: dict[str, list[dict[str, Any]]] = {
    "retail": [
        {"name": "Dry goods", "unit": "bag", "unit_cost": 180.0, "unit_price": 245.0},
        {"name": "Beverages", "unit": "crate", "unit_cost": 95.0, "unit_price": 140.0},
        {"name": "Household items", "unit": "unit", "unit_cost": 60.0, "unit_price": 98.0},
        {"name": "Personal care", "unit": "unit", "unit_cost": 32.0, "unit_price": 58.0},
    ],
    "agriculture": [
        {"name": "Maize", "unit": "50kg bag", "unit_cost": 210.0, "unit_price": 300.0, "is_seasonal": True,
         "peak_months": [5, 6, 7]},
        {"name": "Soya beans", "unit": "50kg bag", "unit_cost": 380.0, "unit_price": 520.0, "is_seasonal": True,
         "peak_months": [6, 7, 8]},
        {"name": "Vegetables", "unit": "crate", "unit_cost": 70.0, "unit_price": 125.0},
        {"name": "Poultry", "unit": "bird", "unit_cost": 55.0, "unit_price": 95.0},
    ],
    "tourism": [
        {"name": "Accommodation", "kind": "service", "unit": "room-night", "unit_cost": 250.0,
         "unit_price": 720.0, "is_seasonal": True, "peak_months": [6, 7, 8, 12]},
        {"name": "Guided tours", "kind": "service", "unit": "tour", "unit_cost": 300.0, "unit_price": 850.0},
        {"name": "Transfers", "kind": "service", "unit": "trip", "unit_cost": 140.0, "unit_price": 320.0},
        {"name": "Curio sales", "unit": "unit", "unit_cost": 45.0, "unit_price": 130.0},
    ],
    "manufacturing": [
        {"name": "Packaged products", "unit": "carton", "unit_cost": 210.0, "unit_price": 330.0},
        {"name": "Bulk orders", "unit": "pallet", "unit_cost": 2400.0, "unit_price": 3450.0},
        {"name": "Custom fabrication", "kind": "service", "unit": "job", "unit_cost": 900.0, "unit_price": 1600.0},
    ],
    "services": [
        {"name": "Consulting", "kind": "service", "unit": "day", "unit_cost": 400.0, "unit_price": 1500.0},
        {"name": "Maintenance contracts", "kind": "service", "unit": "month", "unit_cost": 600.0,
         "unit_price": 1350.0},
        {"name": "Ad-hoc callouts", "kind": "service", "unit": "callout", "unit_cost": 120.0, "unit_price": 380.0},
    ],
    "transport": [
        {"name": "Passenger routes", "kind": "service", "unit": "trip", "unit_cost": 480.0, "unit_price": 780.0},
        {"name": "Freight haulage", "kind": "service", "unit": "load", "unit_cost": 1900.0, "unit_price": 2900.0},
        {"name": "Courier deliveries", "kind": "service", "unit": "parcel", "unit_cost": 25.0, "unit_price": 65.0},
    ],
    "hospitality": [
        {"name": "Food service", "unit": "cover", "unit_cost": 42.0, "unit_price": 110.0},
        {"name": "Beverages", "unit": "unit", "unit_cost": 18.0, "unit_price": 55.0},
        {"name": "Events & catering", "kind": "service", "unit": "event", "unit_cost": 2200.0, "unit_price": 4200.0},
    ],
    "construction": [
        {"name": "Building materials", "unit": "unit", "unit_cost": 140.0, "unit_price": 205.0},
        {"name": "Contract works", "kind": "service", "unit": "project", "unit_cost": 18000.0, "unit_price": 27000.0},
        {"name": "Equipment hire", "kind": "service", "unit": "day", "unit_cost": 350.0, "unit_price": 700.0},
    ],
}


class BusinessService:
    """Application service for the Business aggregate."""

    def __init__(self) -> None:
        self.businesses = BusinessRepository()
        self.reference = ReferenceRepository()

    # -- active business ---------------------------------------------------
    @staticmethod
    def resolve_active(user) -> Business | None:
        """Return the business the user is currently working in."""
        if not user or not user.businesses:
            return None
        stored = session.get(ACTIVE_BUSINESS_KEY)
        if stored:
            for business in user.businesses:
                if business.id == stored:
                    return business
        active = user.businesses[0]
        session[ACTIVE_BUSINESS_KEY] = active.id
        return active

    @staticmethod
    def set_active(user, business_id: int) -> Business:
        for business in user.businesses:
            if business.id == business_id:
                session[ACTIVE_BUSINESS_KEY] = business.id
                return business
        raise NotFoundError("That business is not available on your account.")

    # -- lifecycle ---------------------------------------------------------
    def create(
        self,
        owner,
        *,
        name: str,
        sector_id: int,
        region_id: int,
        founded_on: datetime | None = None,
        employee_count: int = 1,
        monthly_operating_cost: float = 0.0,
        opening_cash_balance: float = 0.0,
        seed_catalogue: bool = True,
        **extra: Any,
    ) -> Business:
        name = (name or "").strip()
        if not name:
            raise ValidationError("Business name is required.")
        if self.businesses.exists(owner_id=owner.id, name=name):
            raise ConflictError(f"You already have a business named '{name}'.")

        sector = self.reference.get(sector_id)
        region = db.session.get(Region, region_id)
        if sector is None:
            raise ValidationError("Select a valid sector.")
        if region is None:
            raise ValidationError("Select a valid region.")

        business = Business(
            owner_id=owner.id,
            sector_id=sector_id,
            region_id=region_id,
            name=name,
            founded_on=founded_on,
            employee_count=max(int(employee_count or 1), 0),
            monthly_operating_cost=float(monthly_operating_cost or 0),
            opening_cash_balance=float(opening_cash_balance or 0),
            target_gross_margin=sector.typical_gross_margin,
            **{k: v for k, v in extra.items() if hasattr(Business, k)},
        )
        db.session.add(business)
        db.session.flush()

        if seed_catalogue:
            self.seed_catalogue(business)

        AuditService.record(
            "create",
            actor=owner,
            entity_type="Business",
            entity_id=business.id,
            description=f"Created business '{business.name}'",
            after={"name": business.name, "sector": sector.code, "region": region.code},
        )
        AuditService.activity(
            f"Created the business profile for {business.name}",
            user=owner,
            business=business,
            action="create",
            entity_type="Business",
            entity_id=business.id,
            icon="building-2",
        )
        return business

    def seed_catalogue(self, business: Business) -> list[ProductCategory]:
        """Give a new business a sector-appropriate starting product catalogue."""
        templates = DEFAULT_CATEGORY_TEMPLATES.get(
            business.sector.code, DEFAULT_CATEGORY_TEMPLATES["retail"]
        )
        created: list[ProductCategory] = []
        for template in templates:
            category = ProductCategory(
                business_id=business.id,
                name=template["name"],
                kind=template.get("kind", "product"),
                unit=template.get("unit", "unit"),
                unit_cost=template.get("unit_cost", 0.0),
                unit_price=template.get("unit_price", 0.0),
                reorder_level=template.get("reorder_level", 20.0),
                is_seasonal=template.get("is_seasonal", False),
                peak_months=template.get("peak_months"),
            )
            db.session.add(category)
            created.append(category)
        db.session.flush()
        return created

    def update_profile(self, business: Business, actor, **attrs: Any) -> Business:
        before = business.to_dict()
        editable = {
            "name", "trading_name", "registration_number", "description", "address", "city",
            "phone", "website", "sector_id", "region_id", "founded_on", "employee_count",
            "monthly_operating_cost", "opening_cash_balance", "target_gross_margin", "currency",
        }
        for key, value in attrs.items():
            if key in editable and value is not None:
                setattr(business, key, value)
        db.session.flush()
        AuditService.record(
            "update",
            actor=actor,
            entity_type="Business",
            entity_id=business.id,
            description=f"Updated business profile '{business.name}'",
            before=before,
            after=business.to_dict(),
        )
        return business

    def refresh_cached_scores(self, business: Business, assessment) -> None:
        business.cached_health_score = assessment.health_score
        business.cached_viability_score = assessment.viability_score
        business.cached_score_band = assessment.band
        business.cached_scored_at = datetime.now(timezone.utc)
        db.session.flush()

    def deactivate(self, business: Business, actor) -> None:
        business.is_active = False
        db.session.flush()
        AuditService.record(
            "update",
            actor=actor,
            entity_type="Business",
            entity_id=business.id,
            description=f"Deactivated business '{business.name}'",
        )
