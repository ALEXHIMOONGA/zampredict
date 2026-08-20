"""Repositories for users, roles, businesses and reference data."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from app.models import Business, Permission, Region, Role, Sector, User
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    model = User

    def by_email(self, email: str) -> User | None:
        stmt = select(User).where(func.lower(User.email) == email.strip().lower()).limit(1)
        return self.session.execute(stmt).scalars().first()

    def by_reset_token(self, token: str) -> User | None:
        return self.get_by(reset_token=token)

    def by_verification_token(self, token: str) -> User | None:
        return self.get_by(email_verification_token=token)

    def email_taken(self, email: str, *, exclude_id: int | None = None) -> bool:
        stmt = select(func.count()).select_from(User).where(
            func.lower(User.email) == email.strip().lower()
        )
        if exclude_id:
            stmt = stmt.where(User.id != exclude_id)
        return int(self.session.execute(stmt).scalar_one()) > 0


class RoleRepository(BaseRepository[Role]):
    model = Role

    def by_name(self, name: str) -> Role | None:
        return self.get_by(name=name)

    def ensure(self, name: str, label: str, description: str = "") -> Role:
        role = self.by_name(name)
        if role:
            return role
        return self.create(name=name, label=label, description=description)

    def ensure_permission(self, code: str, name: str, group: str = "general") -> Permission:
        existing = self.session.execute(
            select(Permission).where(Permission.code == code)
        ).scalars().first()
        if existing:
            return existing
        permission = Permission(code=code, name=name, group=group)
        self.session.add(permission)
        self.session.flush()
        return permission


class BusinessRepository(BaseRepository[Business]):
    model = Business

    def for_owner(self, owner_id: int) -> list[Business]:
        return self.list_by(owner_id=owner_id, order_by=Business.id)

    def by_public_id(self, public_id: str) -> Business | None:
        return self.get_by(public_id=public_id)

    def peers(self, business: Business, *, same_region: bool = False, limit: int = 200) -> list[Business]:
        """Comparable businesses used by the benchmarking engine."""
        stmt = select(Business).where(
            Business.sector_id == business.sector_id,
            Business.id != business.id,
            Business.is_active.is_(True),
        )
        if same_region:
            stmt = stmt.where(Business.region_id == business.region_id)
        return list(self.session.execute(stmt.limit(limit)).scalars().all())

    def cohort_scores(self, sector_id: int) -> list[float]:
        stmt = select(Business.cached_health_score).where(
            Business.sector_id == sector_id, Business.cached_health_score.isnot(None)
        )
        return [float(row[0]) for row in self.session.execute(stmt).all()]


class ReferenceRepository(BaseRepository[Sector]):
    model = Sector

    def sectors(self) -> list[Sector]:
        stmt = select(Sector).where(Sector.is_active.is_(True)).order_by(Sector.sort_order, Sector.name)
        return list(self.session.execute(stmt).scalars().all())

    def sector_by_code(self, code: str) -> Sector | None:
        return self.get_by(code=code)

    def regions(self) -> list[Region]:
        stmt = select(Region).where(Region.is_active.is_(True)).order_by(Region.name)
        return list(self.session.execute(stmt).scalars().all())

    def region_by_code(self, code: str) -> Region | None:
        stmt = select(Region).where(Region.code == code).limit(1)
        return self.session.execute(stmt).scalars().first()

    def sector_choices(self) -> list[tuple[int, str]]:
        return [(s.id, s.name) for s in self.sectors()]

    def region_choices(self) -> list[tuple[int, str]]:
        return [(r.id, f"{r.name} ({r.province})") for r in self.regions()]

    def as_dicts(self) -> dict[str, Any]:
        return {
            "sectors": [s.to_dict() for s in self.sectors()],
            "regions": [r.to_dict() for r in self.regions()],
        }
