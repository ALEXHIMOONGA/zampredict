"""Query surface for transactional sales, expense and inventory data."""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
from sqlalchemy import Select, and_, func, or_, select

from app.models import (
    ExpenseRecord,
    InventorySnapshot,
    ProductCategory,
    SalesRecord,
)
from app.repositories.base import BaseRepository


class SalesRepository(BaseRepository[SalesRecord]):
    model = SalesRecord

    # -- selects ----------------------------------------------------------
    def base_select(self, business_id: int) -> Select:
        return select(SalesRecord).where(SalesRecord.business_id == business_id)

    def search_select(
        self,
        business_id: int,
        *,
        search: str | None = None,
        category_id: int | None = None,
        channel: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        sort: str | None = "transaction_date",
        direction: str = "desc",
    ) -> Select:
        stmt = self.base_select(business_id)
        if category_id:
            stmt = stmt.where(SalesRecord.category_id == category_id)
        if channel:
            stmt = stmt.where(SalesRecord.channel == channel)
        if date_from:
            stmt = stmt.where(SalesRecord.transaction_date >= date_from)
        if date_to:
            stmt = stmt.where(SalesRecord.transaction_date <= date_to)
        if search:
            like = f"%{search.lower()}%"
            stmt = stmt.outerjoin(ProductCategory, SalesRecord.category_id == ProductCategory.id).where(
                or_(
                    func.lower(ProductCategory.name).like(like),
                    func.lower(func.coalesce(SalesRecord.notes, "")).like(like),
                    func.lower(SalesRecord.channel).like(like),
                    func.to_char(SalesRecord.transaction_date, "YYYY-MM-DD").like(like),
                )
            )
        column = {
            "transaction_date": SalesRecord.transaction_date,
            "revenue": SalesRecord.revenue,
            "quantity": SalesRecord.quantity,
            "customer_count": SalesRecord.customer_count,
            "created_at": SalesRecord.created_at,
        }.get(sort or "", SalesRecord.transaction_date)
        stmt = stmt.order_by(column.desc() if direction == "desc" else column.asc(), SalesRecord.id.desc())
        return stmt

    # -- aggregates -------------------------------------------------------
    def date_bounds(self, business_id: int) -> tuple[date | None, date | None]:
        row = self.session.execute(
            select(func.min(SalesRecord.transaction_date), func.max(SalesRecord.transaction_date))
            .where(SalesRecord.business_id == business_id)
        ).one()
        return row[0], row[1]

    def totals(
        self, business_id: int, start: date | None = None, end: date | None = None
    ) -> dict[str, float]:
        conditions = [SalesRecord.business_id == business_id]
        if start:
            conditions.append(SalesRecord.transaction_date >= start)
        if end:
            conditions.append(SalesRecord.transaction_date <= end)
        row = self.session.execute(
            select(
                func.coalesce(func.sum(SalesRecord.revenue), 0.0),
                func.coalesce(func.sum(SalesRecord.cost_of_goods), 0.0),
                func.coalesce(func.sum(SalesRecord.quantity), 0.0),
                func.coalesce(func.sum(SalesRecord.customer_count), 0),
                func.count(SalesRecord.id),
                func.count(func.distinct(SalesRecord.transaction_date)),
            ).where(and_(*conditions))
        ).one()
        revenue, cogs, quantity, customers, rows, trading_days = row
        return {
            "revenue": float(revenue),
            "cost_of_goods": float(cogs),
            "gross_profit": float(revenue) - float(cogs),
            "quantity": float(quantity),
            "customers": int(customers or 0),
            "records": int(rows),
            "trading_days": int(trading_days),
            "average_daily_revenue": float(revenue) / trading_days if trading_days else 0.0,
            "average_basket": float(revenue) / customers if customers else 0.0,
        }

    def daily_series(
        self, business_id: int, start: date | None = None, end: date | None = None
    ) -> pd.DataFrame:
        """Return a dense daily frame: date, revenue, quantity, cogs, customers."""
        conditions = [SalesRecord.business_id == business_id]
        if start:
            conditions.append(SalesRecord.transaction_date >= start)
        if end:
            conditions.append(SalesRecord.transaction_date <= end)
        stmt = (
            select(
                SalesRecord.transaction_date.label("date"),
                func.sum(SalesRecord.revenue).label("revenue"),
                func.sum(SalesRecord.quantity).label("quantity"),
                func.sum(SalesRecord.cost_of_goods).label("cost_of_goods"),
                func.sum(SalesRecord.customer_count).label("customers"),
                func.count(SalesRecord.id).label("transactions"),
            )
            .where(and_(*conditions))
            .group_by(SalesRecord.transaction_date)
            .order_by(SalesRecord.transaction_date)
        )
        rows = self.session.execute(stmt).all()
        if not rows:
            return pd.DataFrame(
                columns=["date", "revenue", "quantity", "cost_of_goods", "customers", "transactions"]
            )
        frame = pd.DataFrame(rows, columns=["date", "revenue", "quantity", "cost_of_goods", "customers", "transactions"])
        frame["date"] = pd.to_datetime(frame["date"])
        frame = frame.set_index("date").asfreq("D")
        for column in ("revenue", "quantity", "cost_of_goods", "customers", "transactions"):
            frame[column] = frame[column].astype(float).fillna(0.0)
        return frame.reset_index()

    def monthly_series(self, business_id: int, months: int = 24) -> list[dict[str, Any]]:
        stmt = (
            select(
                func.date_trunc("month", SalesRecord.transaction_date).label("period"),
                func.sum(SalesRecord.revenue).label("revenue"),
                func.sum(SalesRecord.cost_of_goods).label("cogs"),
                func.sum(SalesRecord.quantity).label("quantity"),
                func.count(func.distinct(SalesRecord.transaction_date)).label("trading_days"),
            )
            .where(SalesRecord.business_id == business_id)
            .group_by("period")
            .order_by("period")
        )
        rows = self.session.execute(stmt).all()[-months:]
        return [
            {
                "period": row.period.date() if hasattr(row.period, "date") else row.period,
                "revenue": float(row.revenue or 0),
                "cogs": float(row.cogs or 0),
                "gross_profit": float(row.revenue or 0) - float(row.cogs or 0),
                "quantity": float(row.quantity or 0),
                "trading_days": int(row.trading_days or 0),
            }
            for row in rows
        ]

    def category_breakdown(
        self, business_id: int, start: date | None = None, end: date | None = None, limit: int = 12
    ) -> list[dict[str, Any]]:
        conditions = [SalesRecord.business_id == business_id]
        if start:
            conditions.append(SalesRecord.transaction_date >= start)
        if end:
            conditions.append(SalesRecord.transaction_date <= end)
        stmt = (
            select(
                ProductCategory.id,
                ProductCategory.name,
                ProductCategory.kind,
                func.sum(SalesRecord.revenue).label("revenue"),
                func.sum(SalesRecord.cost_of_goods).label("cogs"),
                func.sum(SalesRecord.quantity).label("quantity"),
            )
            .join(ProductCategory, SalesRecord.category_id == ProductCategory.id)
            .where(and_(*conditions))
            .group_by(ProductCategory.id, ProductCategory.name, ProductCategory.kind)
            .order_by(func.sum(SalesRecord.revenue).desc())
            .limit(limit)
        )
        rows = self.session.execute(stmt).all()
        total = sum(float(r.revenue or 0) for r in rows) or 1.0
        return [
            {
                "category_id": row.id,
                "name": row.name,
                "kind": row.kind,
                "revenue": float(row.revenue or 0),
                "gross_profit": float(row.revenue or 0) - float(row.cogs or 0),
                "quantity": float(row.quantity or 0),
                "share": round(100.0 * float(row.revenue or 0) / total, 2),
                "margin": round(
                    100.0 * (float(row.revenue or 0) - float(row.cogs or 0)) / (float(row.revenue) or 1.0), 2
                ),
            }
            for row in rows
        ]

    def weekday_profile(self, business_id: int) -> list[dict[str, Any]]:
        stmt = (
            select(
                func.extract("dow", SalesRecord.transaction_date).label("dow"),
                func.avg(SalesRecord.revenue).label("avg_revenue"),
                func.sum(SalesRecord.revenue).label("total_revenue"),
            )
            .where(SalesRecord.business_id == business_id)
            .group_by("dow")
            .order_by("dow")
        )
        names = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
        return [
            {
                "day_index": int(row.dow),
                "day": names[int(row.dow)],
                "average_revenue": float(row.avg_revenue or 0),
                "total_revenue": float(row.total_revenue or 0),
            }
            for row in self.session.execute(stmt).all()
        ]

    def existing_hashes(self, business_id: int, hashes: list[str]) -> set[str]:
        if not hashes:
            return set()
        stmt = select(SalesRecord.row_hash).where(
            SalesRecord.business_id == business_id, SalesRecord.row_hash.in_(hashes)
        )
        return {row[0] for row in self.session.execute(stmt).all() if row[0]}


class ExpenseRepository(BaseRepository[ExpenseRecord]):
    model = ExpenseRecord

    def totals(self, business_id: int, start: date | None = None, end: date | None = None) -> float:
        conditions = [ExpenseRecord.business_id == business_id]
        if start:
            conditions.append(ExpenseRecord.expense_date >= start)
        if end:
            conditions.append(ExpenseRecord.expense_date <= end)
        value = self.session.execute(
            select(func.coalesce(func.sum(ExpenseRecord.amount), 0.0)).where(and_(*conditions))
        ).scalar_one()
        return float(value)

    def by_category(
        self, business_id: int, start: date | None = None, end: date | None = None
    ) -> list[dict[str, Any]]:
        conditions = [ExpenseRecord.business_id == business_id]
        if start:
            conditions.append(ExpenseRecord.expense_date >= start)
        if end:
            conditions.append(ExpenseRecord.expense_date <= end)
        stmt = (
            select(ExpenseRecord.category, func.sum(ExpenseRecord.amount).label("amount"))
            .where(and_(*conditions))
            .group_by(ExpenseRecord.category)
            .order_by(func.sum(ExpenseRecord.amount).desc())
        )
        rows = self.session.execute(stmt).all()
        total = sum(float(r.amount or 0) for r in rows) or 1.0
        return [
            {
                "category": row.category,
                "amount": float(row.amount or 0),
                "share": round(100.0 * float(row.amount or 0) / total, 2),
            }
            for row in rows
        ]

    def monthly_series(self, business_id: int, months: int = 24) -> list[dict[str, Any]]:
        stmt = (
            select(
                func.date_trunc("month", ExpenseRecord.expense_date).label("period"),
                func.sum(ExpenseRecord.amount).label("amount"),
            )
            .where(ExpenseRecord.business_id == business_id)
            .group_by("period")
            .order_by("period")
        )
        rows = self.session.execute(stmt).all()[-months:]
        return [
            {
                "period": row.period.date() if hasattr(row.period, "date") else row.period,
                "amount": float(row.amount or 0),
            }
            for row in rows
        ]

    def daily_series(
        self, business_id: int, start: date | None = None, end: date | None = None
    ) -> pd.DataFrame:
        conditions = [ExpenseRecord.business_id == business_id]
        if start:
            conditions.append(ExpenseRecord.expense_date >= start)
        if end:
            conditions.append(ExpenseRecord.expense_date <= end)
        stmt = (
            select(
                ExpenseRecord.expense_date.label("date"),
                func.sum(ExpenseRecord.amount).label("expenses"),
            )
            .where(and_(*conditions))
            .group_by(ExpenseRecord.expense_date)
            .order_by(ExpenseRecord.expense_date)
        )
        rows = self.session.execute(stmt).all()
        if not rows:
            return pd.DataFrame(columns=["date", "expenses"])
        frame = pd.DataFrame(rows, columns=["date", "expenses"])
        frame["date"] = pd.to_datetime(frame["date"])
        frame["expenses"] = frame["expenses"].astype(float)
        return frame

    def existing_hashes(self, business_id: int, hashes: list[str]) -> set[str]:
        if not hashes:
            return set()
        stmt = select(ExpenseRecord.row_hash).where(
            ExpenseRecord.business_id == business_id, ExpenseRecord.row_hash.in_(hashes)
        )
        return {row[0] for row in self.session.execute(stmt).all() if row[0]}


class InventoryRepository(BaseRepository[InventorySnapshot]):
    model = InventorySnapshot

    def latest_positions(self, business_id: int) -> list[dict[str, Any]]:
        latest_date = self.session.execute(
            select(func.max(InventorySnapshot.snapshot_date)).where(
                InventorySnapshot.business_id == business_id
            )
        ).scalar()
        if not latest_date:
            return []
        stmt = (
            select(InventorySnapshot, ProductCategory.name)
            .outerjoin(ProductCategory, InventorySnapshot.category_id == ProductCategory.id)
            .where(
                InventorySnapshot.business_id == business_id,
                InventorySnapshot.snapshot_date == latest_date,
            )
            .order_by(ProductCategory.name)
        )
        results = []
        for snapshot, name in self.session.execute(stmt).all():
            results.append(
                {
                    "category_id": snapshot.category_id,
                    "category": name or "Unassigned",
                    "snapshot_date": snapshot.snapshot_date,
                    "units_on_hand": snapshot.units_on_hand,
                    "reorder_level": snapshot.reorder_level,
                    "unit_cost": snapshot.unit_cost,
                    "stock_value": snapshot.stock_value,
                    "days_of_cover": snapshot.days_of_cover,
                    "below_reorder": snapshot.units_on_hand <= snapshot.reorder_level,
                }
            )
        return results

    def stock_value(self, business_id: int) -> float:
        return sum(item["stock_value"] for item in self.latest_positions(business_id))


class ProductCategoryRepository(BaseRepository[ProductCategory]):
    model = ProductCategory

    def for_business(self, business_id: int) -> list[ProductCategory]:
        return self.list_by(business_id=business_id, order_by=ProductCategory.name)

    def get_or_create(self, business_id: int, name: str, **defaults: Any) -> ProductCategory:
        existing = self.get_by(business_id=business_id, name=name)
        if existing:
            return existing
        return self.create(business_id=business_id, name=name, **defaults)
