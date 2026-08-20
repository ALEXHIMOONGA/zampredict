"""Dataset ingestion: parse, validate, clean, de-duplicate, preview, commit."""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np
import pandas as pd
from flask import current_app
from werkzeug.datastructures import FileStorage

from app.extensions import db
from app.models import (
    Dataset,
    DatasetIssue,
    DatasetStatus,
    ExpenseRecord,
    RecordSource,
    SalesRecord,
    utcnow,
)
from app.repositories import (
    DatasetRepository,
    ExpenseRepository,
    ProductCategoryRepository,
    SalesRepository,
)
from app.security.sanitize import clean_text, safe_filename
from app.services.audit_service import AuditService
from app.services.ingestion.schema import SCHEMAS, infer_mapping
from app.utils.errors import IngestionError, ValidationError

MAX_PREVIEW_ROWS = 25
MAX_STORED_ISSUES = 500
VALID_CHANNELS = {"in_store", "market", "online", "wholesale", "delivery", "other"}
EXPENSE_CATEGORIES = {
    "rent", "wages", "transport", "utilities", "marketing", "supplies",
    "maintenance", "licences", "finance", "other",
}


@dataclass(slots=True)
class RowIssue:
    row_number: int
    column: str | None
    severity: str
    code: str
    message: str
    raw_value: str | None = None


@dataclass(slots=True)
class ImportResult:
    dataset: Dataset
    preview: list[dict[str, Any]] = field(default_factory=list)
    issues: list[RowIssue] = field(default_factory=list)
    mapping: dict[str, str] = field(default_factory=dict)
    unmapped: list[str] = field(default_factory=list)
    profile: dict[str, Any] = field(default_factory=dict)
    prepared: pd.DataFrame | None = None

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "warning")


class DataImporter:
    """Full ingestion pipeline for CSV / Excel uploads and manual batches."""

    def __init__(self) -> None:
        self.datasets = DatasetRepository()
        self.sales = SalesRepository()
        self.expenses = ExpenseRepository()
        self.categories = ProductCategoryRepository()

    # -- entry points ------------------------------------------------------
    def ingest_upload(
        self,
        business,
        storage: FileStorage,
        *,
        schema: str = "sales",
        uploaded_by=None,
        commit_immediately: bool = True,
    ) -> ImportResult:
        raw = storage.read()
        if not raw:
            raise IngestionError("The uploaded file is empty.")
        extension = Path(storage.filename or "").suffix.lower().lstrip(".")
        allowed = current_app.config["ALLOWED_UPLOAD_EXTENSIONS"]
        if extension not in allowed:
            raise IngestionError(
                f"'{extension or 'unknown'}' files are not supported. "
                f"Upload one of: {', '.join(sorted(allowed))}."
            )

        # Plan limits are enforced here, at the point of ingestion, rather
        # than in the view — so the API, the simple UI and the advanced UI are
        # all covered by the same single check.
        from app.services.billing import current_entitlements

        entitlements = current_entitlements()

        if extension in {"xlsx", "xls"}:
            if not entitlements.can("excel_import"):
                raise IngestionError(
                    "Excel files are part of the Pro plan. Save your file as CSV "
                    "(in Excel: File → Save As → CSV) and upload it again, or "
                    "upgrade to import Excel files directly."
                )

        content_hash = hashlib.sha256(raw).hexdigest()
        duplicate = self.datasets.find_by_hash(business.id, content_hash)
        if duplicate and duplicate.status == DatasetStatus.COMMITTED.value:
            raise IngestionError(
                f"This exact file was already imported on "
                f"{duplicate.committed_at:%d %b %Y} ({duplicate.accepted_rows} rows)."
            )

        frame = self._parse(raw, extension)

        # Row cap, checked after parsing so the message can quote the real
        # number. Refused before anything is written, so a rejected file
        # leaves no partial import behind.
        if entitlements.import_too_large(len(frame)):
            raise IngestionError(
                f"That file has {len(frame):,} rows. The free plan imports "
                f"{entitlements.max_import_rows:,} at a time — split it into "
                "smaller files, or upgrade to bring in the whole book at once."
            )

        stored_name = self._persist_file(business, storage.filename or "upload", raw)

        dataset = Dataset(
            business_id=business.id,
            uploaded_by_id=getattr(uploaded_by, "id", None),
            filename=stored_name,
            original_filename=safe_filename(storage.filename or "upload"),
            content_hash=content_hash,
            byte_size=len(raw),
            source=RecordSource.EXCEL.value if extension in {"xlsx", "xls"} else RecordSource.CSV.value,
            status=DatasetStatus.VALIDATING.value,
            row_count=len(frame),
        )
        db.session.add(dataset)
        db.session.flush()

        result = self._process(business, dataset, frame, schema)
        if commit_immediately and result.error_count < len(frame):
            self.commit(business, result, schema=schema, actor=uploaded_by)
        else:
            dataset.status = (
                DatasetStatus.PREVIEW.value if result.error_count < len(frame) else DatasetStatus.REJECTED.value
            )
            db.session.commit()
        return result

    def ingest_manual(
        self, business, rows: list[dict[str, Any]], *, schema: str = "sales", actor=None
    ) -> ImportResult:
        if not rows:
            raise ValidationError("Add at least one row before saving.")
        frame = pd.DataFrame(rows)
        dataset = Dataset(
            business_id=business.id,
            uploaded_by_id=getattr(actor, "id", None),
            filename=f"manual-{utcnow():%Y%m%d-%H%M%S}",
            original_filename="Manual entry",
            source=RecordSource.MANUAL.value,
            status=DatasetStatus.VALIDATING.value,
            row_count=len(frame),
        )
        db.session.add(dataset)
        db.session.flush()
        result = self._process(business, dataset, frame, schema)
        if result.error_count:
            raise ValidationError(
                result.issues[0].message,
                details=[
                    {"row": i.row_number, "column": i.column, "message": i.message}
                    for i in result.issues[:10]
                ],
            )
        self.commit(business, result, schema=schema, actor=actor)
        return result

    # -- parsing -----------------------------------------------------------
    @staticmethod
    def _parse(raw: bytes, extension: str) -> pd.DataFrame:
        try:
            if extension in {"xlsx", "xls"}:
                frame = pd.read_excel(io.BytesIO(raw), dtype=object)
            else:
                separator = "\t" if extension == "tsv" else None
                text = raw.decode("utf-8-sig", errors="replace")
                frame = pd.read_csv(
                    io.StringIO(text), sep=separator, engine="python", dtype=object,
                    skip_blank_lines=True,
                )
        except Exception as exc:
            raise IngestionError(f"The file could not be read: {exc}") from exc

        frame.columns = [str(c).strip() for c in frame.columns]
        frame = frame.dropna(how="all")
        # Drop unnamed index columns produced by Excel exports.
        frame = frame.loc[:, [c for c in frame.columns if not c.lower().startswith("unnamed")]]
        if frame.empty:
            raise IngestionError("No data rows were found in the file.")
        return frame.reset_index(drop=True)

    @staticmethod
    def _persist_file(business, original_name: str, raw: bytes) -> str:
        directory = Path(current_app.config["UPLOAD_DIR"]) / f"business_{business.id}"
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        name = f"{stamp}-{safe_filename(original_name)}"
        (directory / name).write_bytes(raw)
        return str(Path(f"business_{business.id}") / name)

    # -- validation & cleaning --------------------------------------------
    def _process(self, business, dataset: Dataset, frame: pd.DataFrame, schema: str) -> ImportResult:
        specs = {spec.key: spec for spec in SCHEMAS[schema]}
        mapping_result = infer_mapping(list(frame.columns), schema)
        if not mapping_result.is_valid:
            missing = ", ".join(specs[k].label for k in mapping_result.missing_required)
            dataset.status = DatasetStatus.REJECTED.value
            db.session.commit()
            raise IngestionError(
                f"Required column(s) missing: {missing}. "
                f"Detected headers: {', '.join(frame.columns[:12])}."
            )

        issues: list[RowIssue] = []
        records: list[dict[str, Any]] = []
        repaired = 0

        for position, raw_row in enumerate(frame.to_dict(orient="records"), start=2):
            row: dict[str, Any] = {}
            row_errors = 0
            for key, spec in specs.items():
                source = mapping_result.mapping.get(key)
                value = raw_row.get(source) if source else None
                coerced = spec.coerce(value) if value is not None else None
                if spec.required and coerced is None:
                    issues.append(
                        RowIssue(position, spec.label, "error", "required_missing",
                                 f"{spec.label} is required but was empty or unreadable.",
                                 clean_text(value, max_length=60))
                    )
                    row_errors += 1
                row[key] = coerced
            if row_errors:
                continue

            cleaned, row_issues, was_repaired = (
                self._clean_sales_row(business, row, position)
                if schema == "sales"
                else self._clean_expense_row(row, position)
            )
            issues.extend(row_issues)
            if any(i.severity == "error" for i in row_issues):
                continue
            if was_repaired:
                repaired += 1
            records.append(cleaned)

        prepared = pd.DataFrame(records)
        duplicates = 0
        if not prepared.empty:
            prepared, internal_duplicates = self._drop_internal_duplicates(prepared)
            duplicates += internal_duplicates
            existing = (
                self.sales.existing_hashes(business.id, prepared["row_hash"].tolist())
                if schema == "sales"
                else self.expenses.existing_hashes(business.id, prepared["row_hash"].tolist())
            )
            if existing:
                mask = prepared["row_hash"].isin(existing)
                duplicates += int(mask.sum())
                prepared = prepared[~mask].reset_index(drop=True)

        dataset.column_mapping = mapping_result.mapping
        dataset.accepted_rows = len(prepared)
        dataset.rejected_rows = len({i.row_number for i in issues if i.severity == "error"})
        dataset.duplicate_rows = duplicates
        dataset.repaired_rows = repaired
        date_column = "transaction_date" if schema == "sales" else "expense_date"
        if not prepared.empty:
            dataset.period_start = prepared[date_column].min()
            dataset.period_end = prepared[date_column].max()
        dataset.profile = self._profile(prepared, schema)

        for issue in issues[:MAX_STORED_ISSUES]:
            db.session.add(
                DatasetIssue(
                    dataset_id=dataset.id,
                    row_number=issue.row_number,
                    column_name=issue.column,
                    severity=issue.severity,
                    code=issue.code,
                    message=issue.message,
                    raw_value=issue.raw_value,
                )
            )
        db.session.flush()

        preview = []
        if not prepared.empty:
            preview = (
                prepared.head(MAX_PREVIEW_ROWS)
                .assign(**{date_column: lambda d: d[date_column].astype(str)})
                .drop(columns=["row_hash"], errors="ignore")
                .to_dict(orient="records")
            )

        return ImportResult(
            dataset=dataset,
            preview=preview,
            issues=issues,
            mapping=mapping_result.mapping,
            unmapped=mapping_result.unmapped_headers,
            profile=dataset.profile or {},
            prepared=prepared,
        )

    def _clean_sales_row(
        self, business, row: dict[str, Any], position: int
    ) -> tuple[dict[str, Any], list[RowIssue], bool]:
        issues: list[RowIssue] = []
        repaired = False
        transaction_date: date = row["transaction_date"]

        if transaction_date > date.today():
            issues.append(
                RowIssue(position, "Date", "warning", "future_date",
                         f"{transaction_date:%d %b %Y} is in the future; the row was still imported.")
            )
        if transaction_date.year < 2000:
            issues.append(
                RowIssue(position, "Date", "error", "implausible_date",
                         f"{transaction_date:%d %b %Y} is before 2000 and looks like a typo.")
            )

        quantity = row.get("quantity")
        unit_price = row.get("unit_price")
        revenue = row.get("revenue")
        cogs = row.get("cost_of_goods")

        if revenue is None and quantity is not None and unit_price is not None:
            revenue = quantity * unit_price
            repaired = True
        if quantity is None and revenue is not None and unit_price:
            quantity = revenue / unit_price
            repaired = True
        if unit_price is None and revenue is not None and quantity:
            unit_price = revenue / quantity
            repaired = True
        if revenue is None and quantity is None:
            issues.append(
                RowIssue(position, "Revenue", "error", "no_value",
                         "The row has neither a revenue amount nor a quantity, so it carries no information.")
            )
            return {}, issues, repaired

        revenue = float(revenue or 0)
        quantity = float(quantity or 0)
        unit_price = float(unit_price or 0)

        if revenue < 0:
            issues.append(
                RowIssue(position, "Revenue", "error", "negative_revenue",
                         f"Revenue of {revenue:,.2f} is negative. Record refunds as a separate credit line.")
            )
        if quantity < 0:
            issues.append(
                RowIssue(position, "Quantity", "error", "negative_quantity",
                         f"Quantity of {quantity:,.2f} is negative.")
            )

        category_name = clean_text(row.get("category") or "General", max_length=120, allow_newlines=False)
        category = self.categories.get_or_create(
            business.id, category_name,
            unit_cost=round(cogs / quantity, 2) if cogs and quantity else 0.0,
            unit_price=round(unit_price, 2),
        )

        if cogs is None:
            unit_cost = category.unit_cost or (unit_price * (1 - business.target_gross_margin))
            cogs = unit_cost * quantity
            repaired = True
        cogs = float(cogs or 0)
        if cogs > revenue * 1.5 and revenue > 0:
            issues.append(
                RowIssue(position, "Cost of goods", "warning", "cost_exceeds_revenue",
                         f"Cost ({cogs:,.0f}) is more than 150% of revenue ({revenue:,.0f}). "
                         "Check the figures — the margin calculation will look distorted.")
            )

        channel = (clean_text(row.get("channel") or "in_store", max_length=30, allow_newlines=False)
                   .lower().replace(" ", "_").replace("-", "_"))
        if channel not in VALID_CHANNELS:
            issues.append(
                RowIssue(position, "Channel", "warning", "unknown_channel",
                         f"'{channel}' is not a recognised channel; stored as 'other'.", channel)
            )
            channel = "other"

        cleaned = {
            "transaction_date": transaction_date,
            "category_id": category.id,
            "quantity": round(quantity, 4),
            "unit_price": round(unit_price, 4),
            "revenue": round(revenue, 2),
            "cost_of_goods": round(cogs, 2),
            "discount": round(float(row.get("discount") or 0), 2),
            "customer_count": int(row.get("customer_count") or 0),
            "channel": channel,
            "notes": clean_text(row.get("notes"), max_length=255) or None,
        }
        cleaned["row_hash"] = _row_hash(
            transaction_date, category.id, cleaned["quantity"], cleaned["revenue"], channel
        )
        return cleaned, issues, repaired

    @staticmethod
    def _clean_expense_row(
        row: dict[str, Any], position: int
    ) -> tuple[dict[str, Any], list[RowIssue], bool]:
        issues: list[RowIssue] = []
        amount = float(row.get("amount") or 0)
        if amount < 0:
            issues.append(
                RowIssue(position, "Amount", "error", "negative_amount",
                         "Expense amounts cannot be negative.")
            )
        category = (clean_text(row.get("category") or "other", max_length=60, allow_newlines=False)
                    .lower().replace(" ", "_"))
        if category not in EXPENSE_CATEGORIES:
            issues.append(
                RowIssue(position, "Expense category", "warning", "unknown_category",
                         f"'{category}' is not a standard category; stored as 'other'.", category)
            )
            category = "other"
        cleaned = {
            "expense_date": row["expense_date"],
            "category": category,
            "description": clean_text(row.get("description"), max_length=255) or None,
            "amount": round(amount, 2),
            "is_recurring": bool(row.get("is_recurring")),
        }
        cleaned["row_hash"] = _row_hash(
            cleaned["expense_date"], category, cleaned["amount"], cleaned["description"] or ""
        )
        return cleaned, issues, False

    @staticmethod
    def _drop_internal_duplicates(frame: pd.DataFrame) -> tuple[pd.DataFrame, int]:
        before = len(frame)
        deduped = frame.drop_duplicates(subset=["row_hash"], keep="first").reset_index(drop=True)
        return deduped, before - len(deduped)

    @staticmethod
    def _profile(frame: pd.DataFrame, schema: str) -> dict[str, Any]:
        if frame.empty:
            return {"rows": 0}
        date_column = "transaction_date" if schema == "sales" else "expense_date"
        profile: dict[str, Any] = {
            "rows": int(len(frame)),
            "period_start": str(frame[date_column].min()),
            "period_end": str(frame[date_column].max()),
            "distinct_days": int(frame[date_column].nunique()),
        }
        numeric_columns = [c for c in ("revenue", "quantity", "cost_of_goods", "amount") if c in frame]
        for column in numeric_columns:
            series = frame[column].astype(float)
            profile[column] = {
                "sum": round(float(series.sum()), 2),
                "mean": round(float(series.mean()), 2),
                "median": round(float(series.median()), 2),
                "min": round(float(series.min()), 2),
                "max": round(float(series.max()), 2),
                "zero_rows": int((series == 0).sum()),
            }
        if "category_id" in frame:
            profile["distinct_categories"] = int(frame["category_id"].nunique())
        return profile

    # -- commit ------------------------------------------------------------
    def commit(
        self, business, result: ImportResult, *, schema: str = "sales", actor=None
    ) -> Dataset:
        dataset = result.dataset
        prepared = result.prepared
        if prepared is None or prepared.empty:
            dataset.status = DatasetStatus.REJECTED.value
            db.session.commit()
            raise IngestionError(
                "No rows could be imported. Review the validation report and correct the file."
            )

        model = SalesRecord if schema == "sales" else ExpenseRecord
        payload = prepared.to_dict(orient="records")
        source = dataset.source
        for record in payload:
            record["business_id"] = business.id
            record["dataset_id"] = dataset.id
            record["source"] = source
            record["created_at"] = utcnow()
            record["updated_at"] = utcnow()

        db.session.bulk_insert_mappings(model, payload)
        dataset.status = DatasetStatus.COMMITTED.value
        dataset.committed_at = utcnow()

        AuditService.record(
            "import", actor=actor, entity_type="Dataset", entity_id=dataset.id,
            description=(
                f"Imported {dataset.accepted_rows} {schema} rows into {business.display_name} "
                f"from {dataset.original_filename}"
            ),
        )
        AuditService.activity(
            f"Imported {dataset.accepted_rows:,} {schema} records from {dataset.original_filename}",
            user=actor, business=business, action="import", entity_type="Dataset",
            entity_id=dataset.id, icon="upload",
            payload={
                "accepted": dataset.accepted_rows,
                "rejected": dataset.rejected_rows,
                "duplicates": dataset.duplicate_rows,
            },
        )
        db.session.commit()
        return dataset

    def discard(self, dataset: Dataset, actor=None) -> None:
        dataset.status = DatasetStatus.REJECTED.value
        AuditService.record(
            "delete", actor=actor, entity_type="Dataset", entity_id=dataset.id,
            description=f"Discarded pending import {dataset.original_filename}",
        )
        db.session.commit()

    def delete_dataset(self, dataset: Dataset, actor=None) -> int:
        """Remove a committed dataset and every record it produced."""
        removed = self.sales.delete_where(dataset_id=dataset.id)
        removed += self.expenses.delete_where(dataset_id=dataset.id)
        business_name = dataset.business.display_name
        AuditService.record(
            "delete", actor=actor, entity_type="Dataset", entity_id=dataset.id,
            description=f"Deleted dataset {dataset.original_filename} and {removed} records from {business_name}",
        )
        db.session.delete(dataset)
        db.session.commit()
        return removed


def _row_hash(*parts: Any) -> str:
    payload = "|".join(str(p) for p in parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:40]
