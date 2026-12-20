from __future__ import annotations

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import Enum, ForeignKey, Index, String, UniqueConstraint, func, text, true
from sqlalchemy.orm import Mapped, mapped_column

from fireplan.models.base import Base, CreatedAt, UUIDPrimaryKey


def _str_enum(enum_cls: type[enum.StrEnum], name: str) -> Enum:
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=16,
        values_callable=lambda members: [m.value for m in members],
        validate_strings=True,
    )


class Household(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "households"

    name: Mapped[str] = mapped_column(String(120))
    base_currency: Mapped[str] = mapped_column(String(3), default="GBP", server_default="GBP")
    jurisdiction: Mapped[str] = mapped_column(String(8), default="UK", server_default="UK")


class UserRole(enum.StrEnum):
    ADMIN = "admin"
    MEMBER = "member"


class User(UUIDPrimaryKey, CreatedAt, Base):
    """A login. Distinct from Person (a modelled human with a date of birth)."""

    __tablename__ = "users"

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str | None] = mapped_column(String(200))
    role: Mapped[UserRole] = mapped_column(_str_enum(UserRole, "user_role"))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    last_login_at: Mapped[datetime | None]


class TaxRegion(enum.StrEnum):
    RUK = "ruk"  # England, Wales, Northern Ireland
    SCOTLAND = "scotland"


class Person(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "people"
    __table_args__ = (
        Index(
            "uq_people_one_primary_per_household",
            "household_id",
            unique=True,
            postgresql_where=text("is_primary"),
        ),
    )

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    date_of_birth: Mapped[date]
    tax_region: Mapped[TaxRegion] = mapped_column(
        _str_enum(TaxRegion, "tax_region"), default=TaxRegion.RUK, server_default="ruk"
    )
    is_primary: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Invitation(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "invitations"
    __table_args__ = (UniqueConstraint("household_id", "email"),)

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    email: Mapped[str] = mapped_column(String(320))
    invited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    accepted_at: Mapped[datetime | None]
