"""Operational data: datasets, sales, expenses, inventory and product catalogue."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, DatasetStatus, PublicIdMixin, RecordSource


class ProductCategory(BaseModel):
    """A product or service line within a business."""

    __tablename__ = "product_categories"
    __serialize__ = (
        "id", "business_id", "name", "kind", "unit", "unit_cost",
        "unit_price", "is_seasonal", "peak_months", "is_active",
    )

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), default="product", nullable=False)
    unit: Mapped[str] = mapped_column(String(24), default="unit", nullable=False)
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    unit_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    reorder_level: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    is_seasonal: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    peak_months: Mapped[list[int] | None] = mapped_column(JSONB)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    business = relationship("Business", back_populates="product_categories")
    sales_records = relationship("SalesRecord", back_populates="category")

    __table_args__ = (
        UniqueConstraint("business_id", "name", name="uq_product_category_business_name"),
    )

    @property
    def gross_margin(self) -> float:
        if self.unit_price <= 0:
            return 0.0
        return round((self.unit_price - self.unit_cost) / self.unit_price, 4)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ProductCategory {self.name}>"


class Dataset(BaseModel, PublicIdMixin):
    """A single import batch (upload or manual entry session)."""

    __tablename__ = "datasets"
    __serialize__ = (
        "id", "public_id", "business_id", "filename", "original_filename",
        "source", "status", "row_count", "accepted_rows", "rejected_rows",
        "duplicate_rows", "period_start", "period_end", "created_at",
    )

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    uploaded_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    byte_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source: Mapped[str] = mapped_column(String(20), default=RecordSource.CSV.value, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=DatasetStatus.UPLOADED.value, nullable=False, index=True
    )

    row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    accepted_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rejected_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    repaired_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    column_mapping: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    notes: Mapped[str | None] = mapped_column(Text())
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    business = relationship("Business", back_populates="datasets")
    issues = relationship(
        "DatasetIssue", back_populates="dataset", cascade="all, delete-orphan", lazy="selectin"
    )
    sales_records = relationship("SalesRecord", back_populates="dataset")

    __table_args__ = (
        Index("ix_dataset_business_status", "business_id", "status"),
    )

    @property
    def quality_score(self) -> float:
        if not self.row_count:
            return 0.0
        return round(100.0 * self.accepted_rows / self.row_count, 1)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Dataset {self.original_filename} {self.status}>"


class DatasetIssue(BaseModel):
    """A row-level validation finding produced during ingestion."""

    __tablename__ = "dataset_issues"
    __serialize__ = ("id", "row_number", "column_name", "severity", "code", "message", "raw_value")

    dataset_id: Mapped[int] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    column_name: Mapped[str | None] = mapped_column(String(80))
    severity: Mapped[str] = mapped_column(String(16), default="error", nullable=False)
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    message: Mapped[str] = mapped_column(String(400), nullable=False)
    raw_value: Mapped[str | None] = mapped_column(String(200))

    dataset = relationship("Dataset", back_populates="issues")

    __table_args__ = (
        Index("ix_dataset_issue_dataset_severity", "dataset_id", "severity"),
    )


class SalesRecord(BaseModel):
    """Fact table: one row per product/day of trading activity."""

    __tablename__ = "sales_records"
    __serialize__ = (
        "id", "business_id", "transaction_date", "category_id", "quantity",
        "unit_price", "revenue", "cost_of_goods", "customer_count", "channel",
    )

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dataset_id: Mapped[int | None] = mapped_column(
        ForeignKey("datasets.id", ondelete="SET NULL"), index=True
    )
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("product_categories.id", ondelete="SET NULL"), index=True
    )

    transaction_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    quantity: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    unit_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    revenue: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cost_of_goods: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    discount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    customer_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    channel: Mapped[str] = mapped_column(String(30), default="in_store", nullable=False)
    source: Mapped[str] = mapped_column(String(20), default=RecordSource.CSV.value, nullable=False)
    row_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    notes: Mapped[str | None] = mapped_column(String(255))

    business = relationship("Business", back_populates="sales_records")
    dataset = relationship("Dataset", back_populates="sales_records")
    category = relationship("ProductCategory", back_populates="sales_records")

    __table_args__ = (
        CheckConstraint("quantity >= 0", name="ck_sales_quantity_non_negative"),
        CheckConstraint("revenue >= 0", name="ck_sales_revenue_non_negative"),
        Index("ix_sales_business_date", "business_id", "transaction_date"),
        Index("ix_sales_business_category_date", "business_id", "category_id", "transaction_date"),
        UniqueConstraint("business_id", "row_hash", name="uq_sales_business_rowhash"),
    )

    @property
    def gross_profit(self) -> float:
        return round(self.revenue - self.cost_of_goods - self.discount, 2)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<SalesRecord {self.transaction_date} K{self.revenue:,.2f}>"


class ExpenseRecord(BaseModel):
    """Operating expenditure, used by the cash-flow and viability engines."""

    __tablename__ = "expense_records"
    __serialize__ = ("id", "business_id", "expense_date", "category", "amount", "is_recurring")

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("datasets.id", ondelete="SET NULL"))
    expense_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(60), default="operations", nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(String(255))
    amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    is_recurring: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source: Mapped[str] = mapped_column(String(20), default=RecordSource.MANUAL.value, nullable=False)
    row_hash: Mapped[str | None] = mapped_column(String(64), index=True)

    business = relationship("Business", back_populates="expense_records")

    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_expense_amount_non_negative"),
        Index("ix_expense_business_date", "business_id", "expense_date"),
        UniqueConstraint("business_id", "row_hash", name="uq_expense_business_rowhash"),
    )


class InventorySnapshot(BaseModel):
    """Point-in-time stock position for a product line."""

    __tablename__ = "inventory_snapshots"
    __serialize__ = (
        "id", "business_id", "category_id", "snapshot_date",
        "units_on_hand", "unit_cost", "days_of_cover",
    )

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("product_categories.id", ondelete="CASCADE"), index=True
    )
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    units_on_hand: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    reorder_level: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    days_of_cover: Mapped[float | None] = mapped_column(Float)

    business = relationship("Business", back_populates="inventory_snapshots")
    category = relationship("ProductCategory")

    __table_args__ = (
        UniqueConstraint(
            "business_id", "category_id", "snapshot_date", name="uq_inventory_business_cat_date"
        ),
        Index("ix_inventory_business_date", "business_id", "snapshot_date"),
    )

    @property
    def stock_value(self) -> float:
        return round(self.units_on_hand * self.unit_cost, 2)
