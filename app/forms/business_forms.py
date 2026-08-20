"""Business, data-entry and settings forms."""

from __future__ import annotations

from datetime import date

from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileRequired
from wtforms import (
    BooleanField,
    DateField,
    DecimalField,
    IntegerField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Length, NumberRange, Optional, URL, ValidationError


class BusinessProfileForm(FlaskForm):
    name = StringField(
        "Registered business name",
        validators=[DataRequired("Enter the business name."), Length(min=2, max=160)],
    )
    trading_name = StringField("Trading name", validators=[Optional(), Length(max=160)])
    sector_id = SelectField("Sector", coerce=int, validators=[DataRequired("Choose a sector.")])
    region_id = SelectField("Province", coerce=int, validators=[DataRequired("Choose a province.")])
    city = StringField("Town or city", validators=[Optional(), Length(max=80)])
    address = StringField("Trading address", validators=[Optional(), Length(max=255)])
    phone = StringField("Business phone", validators=[Optional(), Length(max=32)])
    website = StringField("Website", validators=[Optional(), URL(message="Enter a full URL including https://"), Length(max=160)])
    registration_number = StringField("PACRA registration number", validators=[Optional(), Length(max=60)])
    founded_on = DateField("Trading since", validators=[Optional()])
    employee_count = IntegerField(
        "Employees",
        default=1,
        validators=[DataRequired("Enter the number of employees."), NumberRange(min=0, max=5000)],
    )
    monthly_operating_cost = DecimalField(
        "Monthly operating cost (K)",
        places=2,
        default=0,
        validators=[Optional(), NumberRange(min=0, max=100_000_000)],
        description="Rent, wages, transport, utilities and other running costs.",
    )
    opening_cash_balance = DecimalField(
        "Cash on hand at start (K)",
        places=2,
        default=0,
        validators=[Optional(), NumberRange(min=-10_000_000, max=1_000_000_000)],
        description="Used as the starting point for the cash runway calculation.",
    )
    target_gross_margin = DecimalField(
        "Target gross margin",
        places=3,
        default=0.30,
        validators=[Optional(), NumberRange(min=0, max=0.95)],
        description="Expressed as a decimal, e.g. 0.30 for 30%.",
    )
    description = TextAreaField("What the business does", validators=[Optional(), Length(max=2000)])
    submit = SubmitField("Save business")

    def validate_founded_on(self, field) -> None:
        if field.data and field.data > date.today():
            raise ValidationError("The founding date cannot be in the future.")


class UploadForm(FlaskForm):
    file = FileField(
        "Data file",
        validators=[
            FileRequired("Choose a file to upload."),
            FileAllowed(["csv", "xlsx", "xls", "tsv"], "Upload a CSV, TSV or Excel file."),
        ],
    )
    schema = SelectField(
        "What is in this file?",
        choices=[("sales", "Sales records"), ("expenses", "Operating expenses")],
        default="sales",
    )
    review_before_import = BooleanField("Review the validation report before importing", default=True)
    submit = SubmitField("Upload and validate")


class SalesEntryForm(FlaskForm):
    transaction_date = DateField(
        "Date", default=date.today, validators=[DataRequired("Choose the trading date.")]
    )
    category_id = SelectField("Product or service", coerce=int, validators=[Optional()])
    new_category = StringField(
        "…or add a new line", validators=[Optional(), Length(max=120)],
        description="Leave blank to use the selection above.",
    )
    quantity = DecimalField("Quantity", places=2, default=0, validators=[Optional(), NumberRange(min=0)])
    unit_price = DecimalField("Unit price (K)", places=2, default=0, validators=[Optional(), NumberRange(min=0)])
    revenue = DecimalField("Revenue (K)", places=2, default=0, validators=[Optional(), NumberRange(min=0)])
    cost_of_goods = DecimalField("Cost of goods (K)", places=2, default=0, validators=[Optional(), NumberRange(min=0)])
    customer_count = IntegerField("Customers", default=0, validators=[Optional(), NumberRange(min=0, max=1_000_000)])
    channel = SelectField(
        "Channel",
        choices=[
            ("in_store", "In store"), ("market", "Market"), ("online", "Online"),
            ("wholesale", "Wholesale"), ("delivery", "Delivery"), ("other", "Other"),
        ],
        default="in_store",
    )
    notes = StringField("Note", validators=[Optional(), Length(max=255)])
    submit = SubmitField("Add record")

    def validate(self, extra_validators=None) -> bool:  # type: ignore[override]
        if not super().validate(extra_validators):
            return False
        if not (self.revenue.data or (self.quantity.data and self.unit_price.data)):
            self.revenue.errors.append(
                "Enter a revenue amount, or both a quantity and a unit price."
            )
            return False
        if self.transaction_date.data and self.transaction_date.data > date.today():
            self.transaction_date.errors.append("The date cannot be in the future.")
            return False
        if not self.category_id.data and not (self.new_category.data or "").strip():
            self.category_id.errors.append("Choose a product line or add a new one.")
            return False
        return True


class ExpenseEntryForm(FlaskForm):
    expense_date = DateField("Date", default=date.today, validators=[DataRequired()])
    category = SelectField(
        "Category",
        choices=[
            ("rent", "Rent"), ("wages", "Wages & salaries"), ("transport", "Transport"),
            ("utilities", "Utilities"), ("marketing", "Marketing"), ("supplies", "Supplies"),
            ("maintenance", "Maintenance"), ("licences", "Licences & fees"),
            ("finance", "Finance costs"), ("other", "Other"),
        ],
        default="rent",
    )
    description = StringField("Description", validators=[Optional(), Length(max=255)])
    amount = DecimalField(
        "Amount (K)", places=2,
        validators=[DataRequired("Enter the amount."), NumberRange(min=0, max=100_000_000)],
    )
    is_recurring = BooleanField("This cost repeats every month")
    submit = SubmitField("Add expense")


class ProductCategoryForm(FlaskForm):
    name = StringField("Name", validators=[DataRequired("Name the product line."), Length(max=120)])
    kind = SelectField("Type", choices=[("product", "Product"), ("service", "Service")], default="product")
    unit = StringField("Unit", default="unit", validators=[Optional(), Length(max=24)])
    unit_cost = DecimalField("Unit cost (K)", places=2, default=0, validators=[Optional(), NumberRange(min=0)])
    unit_price = DecimalField("Unit price (K)", places=2, default=0, validators=[Optional(), NumberRange(min=0)])
    reorder_level = DecimalField("Reorder level", places=2, default=0, validators=[Optional(), NumberRange(min=0)])
    is_seasonal = BooleanField("Demand is seasonal")
    submit = SubmitField("Save product line")


class NotificationForm(FlaskForm):
    notify_email = BooleanField("Email me about my account", default=True)
    notify_alerts = BooleanField("Email me when a new high-priority insight appears", default=True)
    notify_weekly_digest = BooleanField("Send me a weekly performance digest", default=True)
    submit = SubmitField("Save preferences")


class ProfileForm(FlaskForm):
    full_name = StringField("Full name", validators=[DataRequired(), Length(min=2, max=120)])
    email = StringField("Email address", validators=[DataRequired(), Length(max=190)])
    phone = StringField("Mobile number", validators=[Optional(), Length(max=32)])
    job_title = StringField("Role", validators=[Optional(), Length(max=80)])
    submit = SubmitField("Save profile")


class SeasonalFactorForm(FlaskForm):
    name = StringField("Event name", validators=[DataRequired(), Length(max=120)])
    factor_type = SelectField(
        "Type",
        choices=[
            ("ceremony", "Traditional ceremony"), ("holiday", "Public holiday"),
            ("agricultural", "Agricultural cycle"), ("economic", "Economic cycle"),
            ("school", "School calendar"),
        ],
        default="ceremony",
    )
    start_month = IntegerField("Start month", validators=[DataRequired(), NumberRange(min=1, max=12)])
    start_day = IntegerField("Start day", validators=[DataRequired(), NumberRange(min=1, max=31)])
    end_month = IntegerField("End month", validators=[DataRequired(), NumberRange(min=1, max=12)])
    end_day = IntegerField("End day", validators=[DataRequired(), NumberRange(min=1, max=31)])
    region_code = SelectField("Region", validators=[DataRequired()])
    sector_code = SelectField("Sector (optional)", validators=[Optional()])
    impact_multiplier = DecimalField(
        "Demand multiplier", places=3,
        validators=[DataRequired(), NumberRange(min=0.05, max=6.0)],
        description="1.00 means no effect. 1.50 means demand rises by 50%.",
    )
    confidence = DecimalField(
        "Confidence", places=2, default=0.8, validators=[DataRequired(), NumberRange(min=0.05, max=1.0)]
    )
    lead_days = IntegerField("Ramp-up days", default=7, validators=[Optional(), NumberRange(min=0, max=90)])
    lag_days = IntegerField("Ramp-down days", default=3, validators=[Optional(), NumberRange(min=0, max=90)])
    description = TextAreaField("Description", validators=[Optional(), Length(max=2000)])
    is_active = BooleanField("Active", default=True)
    submit = SubmitField("Save factor")
