"""Shared API field types."""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, PlainSerializer, StringConstraints
from pydantic.json_schema import WithJsonSchema

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
CurrencyCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]

_MAX_ABS = Decimal(10) ** 14  # NUMERIC(20, 6) holds 14 integer digits
_MAX_PLACES = 6


def _parse_decimal(value: Any) -> Decimal:
    # Floats are rejected outright: money travels as strings (ADR 0002).
    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError('send decimal values as strings, e.g. "1234.56"')
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int | str):
        try:
            result = Decimal(str(value).strip().replace(",", ""))
        except InvalidOperation as exc:
            raise ValueError("not a decimal number") from exc
    else:
        raise ValueError("not a decimal number")
    if not result.is_finite():
        raise ValueError("not a finite number")
    if abs(result) >= _MAX_ABS:
        raise ValueError("number is too large")
    exponent = result.as_tuple().exponent
    if (
        isinstance(exponent, int)
        and exponent < -_MAX_PLACES
        and result != result.quantize(Decimal(1).scaleb(-_MAX_PLACES))
    ):
        raise ValueError(f"at most {_MAX_PLACES} decimal places")
    return result


def format_decimal(value: Decimal) -> str:
    """Plain (non-scientific) string without trailing zeros: 1.500000 -> "1.5", 100 -> "100"."""
    if value == 0:
        return "0"
    text = format(value.normalize(), "f")
    return text


_DECIMAL_JSON_SCHEMA = WithJsonSchema(
    {"type": "string", "pattern": r"^-?\d+(\.\d+)?$", "examples": ["1234.56"]}
)
_QUANTUM = Decimal(1).scaleb(-_MAX_PLACES)

DecimalStr = Annotated[
    Decimal,
    BeforeValidator(_parse_decimal),
    PlainSerializer(format_decimal, return_type=str),
    _DECIMAL_JSON_SCHEMA,
]


def _round_derived(value: Any) -> Decimal:
    if isinstance(value, Decimal) and value.is_finite():
        return value.quantize(_QUANTUM, rounding=ROUND_HALF_EVEN)
    return _parse_decimal(value)


# For values the server computes (FX conversions, average cost, units x price): these carry
# more precision than NUMERIC(20, 6), so they're rounded to 6 places instead of rejected.
# Response models only; request fields use the strict DecimalStr.
DecimalOut = Annotated[
    Decimal,
    BeforeValidator(_round_derived),
    PlainSerializer(format_decimal, return_type=str),
    _DECIMAL_JSON_SCHEMA,
]


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)
