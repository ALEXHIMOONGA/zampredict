"""Forms for the simple interface.

These are separate from the forms in :mod:`app.forms.business_forms` even
though they write to the same tables, because the two interfaces ask for
genuinely different things. ``SalesEntryForm`` has ten fields and expects the
user to understand unit price, cost of goods and channel. ``SimpleSalesForm``
has three, and the labels are questions.

Validation messages here are written to be read by somebody who is worried
they have broken something: they say what to do, never what was invalid.
"""

from __future__ import annotations

from datetime import date

from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileRequired
from wtforms import DateField, DecimalField, SelectField, StringField, SubmitField
from wtforms.validators import DataRequired, Length, NumberRange, Optional, ValidationError


class SimpleSalesForm(FlaskForm):
    """One day's takings. Three questions, one of them already answered."""

    sold_on = DateField(
        "What day was this?",
        default=date.today,
        validators=[DataRequired("Please choose the day.")],
    )
    what_sold = StringField(
        "What did you sell?",
        validators=[Optional(), Length(max=120)],
        description="For example: vegetables, hair braiding, chickens. You can leave this out.",
    )
    amount = DecimalField(
        "How much money came in?",
        places=2,
        validators=[
            DataRequired("Please put in how much money you took."),
            NumberRange(min=0, max=100_000_000, message="Please put in an amount of K0 or more."),
        ],
    )
    submit = SubmitField("Save today's sales")

    def validate_sold_on(self, field) -> None:
        if field.data and field.data > date.today():
            raise ValidationError("That day has not happened yet. Please pick today or a day before.")


class SimpleUploadForm(FlaskForm):
    """A file from a phone or a computer.

    The accepted extensions are set by the view from the user's plan, because
    Excel import is a Pro capability while CSV is available to everybody.
    """

    file = FileField(
        "Choose your file",
        validators=[
            FileRequired("Please choose a file first."),
            FileAllowed(
                ["csv", "tsv", "xlsx", "xls"],
                "That kind of file will not work. Please use a CSV file.",
            ),
        ],
    )
    submit = SubmitField("Send my file")


class SimpleBusinessForm(FlaskForm):
    """The smallest business profile that still produces useful analysis."""

    name = StringField(
        "What is your business called?",
        validators=[DataRequired("Please put in the name of your business."), Length(min=2, max=160)],
    )
    sector_id = SelectField(
        "What kind of business is it?",
        coerce=int,
        validators=[DataRequired("Please choose the kind of business.")],
    )
    region_id = SelectField(
        "Where do you trade?",
        coerce=int,
        validators=[DataRequired("Please choose where you trade.")],
    )
    submit = SubmitField("Save my business")
