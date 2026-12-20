"""API request/response models."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator

from fireplan.models import TaxRegion, UserRole

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
CurrencyCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- auth ---------------------------------------------------------------------------


class OidcProvider(ApiModel):
    id: str
    name: str


class AuthProviders(ApiModel):
    oidc: list[OidcProvider]
    local_enabled: bool


class LocalLoginRequest(ApiModel):
    email: EmailStr
    password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]


# --- household & users --------------------------------------------------------------


class HouseholdOut(ApiModel):
    id: uuid.UUID
    name: str
    base_currency: str
    jurisdiction: str


class HouseholdUpdate(ApiModel):
    name: Name | None = None
    base_currency: CurrencyCode | None = None


class UserOut(ApiModel):
    id: uuid.UUID
    email: str
    name: str | None
    role: UserRole
    is_active: bool
    last_login_at: datetime | None


class MeOut(ApiModel):
    user: UserOut
    household: HouseholdOut


class MemberUpdate(ApiModel):
    role: UserRole | None = None
    is_active: bool | None = None


class InvitationCreate(ApiModel):
    email: EmailStr


class InvitationOut(ApiModel):
    id: uuid.UUID
    email: str
    created_at: datetime
    accepted_at: datetime | None


# --- people -------------------------------------------------------------------------


def _check_dob(value: date | None) -> date | None:
    if value is not None and not (date(1900, 1, 1) <= value <= date.today()):
        raise ValueError("date of birth must be between 1900-01-01 and today")
    return value


class PersonCreate(ApiModel):
    name: Name
    date_of_birth: date
    tax_region: TaxRegion = TaxRegion.RUK
    is_primary: bool = False

    _dob = field_validator("date_of_birth")(_check_dob)


class PersonUpdate(ApiModel):
    name: Name | None = None
    date_of_birth: date | None = None
    tax_region: TaxRegion | None = None
    is_primary: bool | None = None

    _dob = field_validator("date_of_birth")(_check_dob)


class PersonOut(ApiModel):
    id: uuid.UUID
    name: str
    date_of_birth: date
    tax_region: TaxRegion
    is_primary: bool


class Status(ApiModel):
    status: str = Field(examples=["ok"])
