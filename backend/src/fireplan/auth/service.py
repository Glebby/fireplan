"""Login decisions and session lifecycle."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from fireplan.config import Settings
from fireplan.models import AuthSession, Household, Invitation, User, UserRole
from fireplan.security.tokens import hash_token, new_session_token

# Serialises concurrent first logins so exactly one household/admin is created.
_LOGIN_LOCK_KEY = 0x0F12E_9A11


class LoginNotAllowed(Exception):
    pass


def utcnow() -> datetime:
    return datetime.now(UTC)


async def resolve_login(
    db: AsyncSession, settings: Settings, *, email: str, name: str | None
) -> User:
    """Finds or creates the user for a verified email.

    Rules (single-household mode):
    - existing active user → logged in;
    - otherwise the email must be in FIREPLAN_ALLOWED_EMAILS or have a pending invitation;
    - the very first user creates the household and becomes admin, later users join as members.
    """
    email = email.strip().lower()
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOGIN_LOCK_KEY})

    user = await db.scalar(select(User).where(User.email == email))
    if user is not None:
        if not user.is_active:
            raise LoginNotAllowed("user is deactivated")
        user.last_login_at = utcnow()
        if name and not user.name:
            user.name = name
        await db.flush()
        return user

    household = await db.scalar(select(Household).order_by(Household.created_at).limit(1))
    invitation = None
    if household is not None:
        invitation = await db.scalar(
            select(Invitation).where(
                Invitation.household_id == household.id,
                Invitation.email == email,
                Invitation.accepted_at.is_(None),
            )
        )

    if email not in settings.allowed_emails and invitation is None:
        raise LoginNotAllowed("email is not allowed")

    if household is None:
        household = Household(name="My household")
        db.add(household)
        await db.flush()
        role = UserRole.ADMIN
    else:
        role = UserRole.MEMBER

    user = User(
        household_id=household.id, email=email, name=name, role=role, last_login_at=utcnow()
    )
    db.add(user)
    if invitation is not None:
        invitation.accepted_at = utcnow()
    await db.flush()
    return user


async def create_session(
    db: AsyncSession, settings: Settings, user: User, *, user_agent: str | None
) -> str:
    token, digest = new_session_token()
    db.add(
        AuthSession(
            user_id=user.id,
            token_hash=digest,
            expires_at=utcnow() + timedelta(days=settings.session_ttl_days),
            user_agent=user_agent[:400] if user_agent else None,
        )
    )
    await db.flush()
    return token


async def revoke_session(db: AsyncSession, token: str) -> None:
    await db.execute(delete(AuthSession).where(AuthSession.token_hash == hash_token(token)))
