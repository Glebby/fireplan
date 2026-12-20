from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fireplan.api.auth import safe_next_url
from fireplan.auth.deps import SESSION_COOKIE
from fireplan.auth.service import LoginNotAllowed, resolve_login, utcnow
from fireplan.models import AuthSession, Household, Invitation, User, UserRole
from fireplan.security.passwords import hash_password
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import ALICE, BOB, AppFactory, LoginAs, make_client, make_settings

# --- login rules --------------------------------------------------------------------


async def test_first_allowed_user_creates_household_and_is_admin(
    db: async_sessionmaker[AsyncSession],
) -> None:
    async with db() as session:
        user = await resolve_login(session, make_settings(), email="Alice@Example.com", name="A")
        await session.commit()
    assert user.email == ALICE
    assert user.role is UserRole.ADMIN


async def test_second_allowed_user_joins_same_household_as_member(
    db: async_sessionmaker[AsyncSession],
) -> None:
    async with db() as session:
        alice = await resolve_login(session, make_settings(), email=ALICE, name=None)
        bob = await resolve_login(session, make_settings(), email=BOB, name=None)
        await session.commit()
        households = (await session.scalars(select(Household))).all()
    assert bob.household_id == alice.household_id
    assert bob.role is UserRole.MEMBER
    assert len(households) == 1


async def test_unlisted_email_is_rejected(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as session:
        with pytest.raises(LoginNotAllowed):
            await resolve_login(session, make_settings(), email="eve@example.com", name=None)


async def test_empty_allowlist_rejects_even_the_first_user(
    db: async_sessionmaker[AsyncSession],
) -> None:
    async with db() as session:
        with pytest.raises(LoginNotAllowed):
            await resolve_login(session, make_settings(allowed_emails=[]), email=ALICE, name=None)


async def test_invited_email_may_join(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as session:
        alice = await resolve_login(session, make_settings(), email=ALICE, name=None)
        session.add(Invitation(household_id=alice.household_id, email="carol@example.com"))
        await session.flush()
        carol = await resolve_login(session, make_settings(), email="carol@example.com", name=None)
        invitation = await session.scalar(select(Invitation))
        await session.commit()
    assert carol.household_id == alice.household_id
    assert invitation is not None and invitation.accepted_at is not None


async def test_deactivated_user_is_rejected(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as session:
        alice = await resolve_login(session, make_settings(), email=ALICE, name=None)
        alice.is_active = False
        await session.flush()
        with pytest.raises(LoginNotAllowed):
            await resolve_login(session, make_settings(), email=ALICE, name=None)


# --- sessions -----------------------------------------------------------------------


async def test_me_requires_authentication(client: AsyncClient) -> None:
    assert (await client.get("/api/me")).status_code == 401


async def test_me_returns_user_and_household(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client, ALICE, "Alice")
    response = await client.get("/api/me")
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["email"] == ALICE
    assert body["user"]["role"] == "admin"
    assert body["household"]["base_currency"] == "GBP"


async def test_logout_revokes_session(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    token = client.cookies[SESSION_COOKIE]
    assert (await client.post("/api/auth/logout")).status_code == 204
    client.cookies.set(SESSION_COOKIE, token)  # replaying the old token must fail
    assert (await client.get("/api/me")).status_code == 401


async def test_expired_session_is_rejected(
    client: AsyncClient, login_as: LoginAs, db: async_sessionmaker[AsyncSession]
) -> None:
    await login_as(client)
    async with db() as session:
        await session.execute(
            update(AuthSession).values(expires_at=utcnow() - timedelta(seconds=1))
        )
        await session.commit()
    assert (await client.get("/api/me")).status_code == 401


async def test_bearer_token_works_and_skips_csrf_header(
    app: FastAPI, client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    token = client.cookies[SESSION_COOKIE]
    async with make_client(app, csrf_header=False) as native:
        headers = {"Authorization": f"Bearer {token}"}
        assert (await native.get("/api/me", headers=headers)).status_code == 200
        response = await native.post(
            "/api/people", json={"name": "A", "date_of_birth": "1980-01-01"}, headers=headers
        )
        assert response.status_code == 201


async def test_state_changing_request_without_client_header_is_refused(
    app: FastAPI, client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    async with make_client(app, csrf_header=False) as browser:
        browser.cookies.set(SESSION_COOKIE, client.cookies[SESSION_COOKIE])
        response = await browser.post(
            "/api/people", json={"name": "A", "date_of_birth": "1980-01-01"}
        )
    assert response.status_code == 403


# --- local login --------------------------------------------------------------------


@pytest.fixture
def local_app(app_factory: AppFactory) -> FastAPI:
    return app_factory(
        local_admin_email="root@example.com",
        local_admin_password_hash=hash_password("correct horse battery"),
        allowed_emails=[],
    )


async def test_local_login_success_sets_cookie(local_app: FastAPI) -> None:
    async with make_client(local_app) as c:
        response = await c.post(
            "/api/auth/local",
            json={"email": "ROOT@example.com", "password": "correct horse battery"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["user"]["role"] == "admin"
        assert SESSION_COOKIE in c.cookies
        assert (await c.get("/api/me")).status_code == 200


@pytest.mark.parametrize(
    ("email", "password"),
    [("root@example.com", "wrong"), ("other@example.com", "correct horse battery")],
)
async def test_local_login_rejects_bad_credentials(
    local_app: FastAPI, email: str, password: str
) -> None:
    async with make_client(local_app) as c:
        response = await c.post("/api/auth/local", json={"email": email, "password": password})
    assert response.status_code == 401


async def test_local_login_disabled_by_default(client: AsyncClient) -> None:
    response = await client.post("/api/auth/local", json={"email": ALICE, "password": "x"})
    assert response.status_code == 404


# --- providers & OIDC callback ------------------------------------------------------


async def test_providers_lists_configured_oidc(app_factory: AppFactory) -> None:
    app = app_factory(google_client_id="id", google_client_secret="secret")
    async with make_client(app) as c:
        body = (await c.get("/api/auth/providers")).json()
    assert body == {"oidc": [{"id": "google", "name": "Google"}], "local_enabled": False}


async def _fake_callback(app: FastAPI, userinfo: dict[str, Any]) -> Any:
    google = app.state.oauth.create_client("google")

    async def fake_authorize_access_token(request: Any) -> dict[str, Any]:
        return {"access_token": "x", "userinfo": userinfo}

    google.authorize_access_token = fake_authorize_access_token
    async with make_client(app) as c:
        response = await c.get("/api/auth/callback/google", follow_redirects=False)
        return response, dict(c.cookies)


async def test_oidc_callback_logs_in_allowed_user(app_factory: AppFactory) -> None:
    app = app_factory(google_client_id="id", google_client_secret="secret")
    response, cookies = await _fake_callback(
        app, {"email": ALICE, "email_verified": True, "name": "Alice"}
    )
    assert response.status_code == 302
    assert response.headers["location"] == "http://testserver/"
    assert SESSION_COOKIE in cookies

    async with app.state.sessionmaker() as session:
        user = await session.scalar(select(User))
    assert user is not None and user.name == "Alice"


@pytest.mark.parametrize(
    ("userinfo", "error"),
    [
        ({"email": "eve@example.com", "email_verified": True}, "not_allowed"),
        ({"email": ALICE, "email_verified": False}, "unverified_email"),
    ],
)
async def test_oidc_callback_rejections_redirect_with_error(
    app_factory: AppFactory, userinfo: dict[str, Any], error: str
) -> None:
    app = app_factory(google_client_id="id", google_client_secret="secret")
    response, cookies = await _fake_callback(app, userinfo)
    assert response.status_code == 302
    assert response.headers["location"] == f"http://testserver/login?error={error}"
    assert SESSION_COOKIE not in cookies


@pytest.mark.parametrize(
    ("next_path", "expected"),
    [
        (None, "http://testserver/"),
        ("/planner", "http://testserver/planner"),
        ("https://evil.example", "http://testserver/"),
        ("//evil.example", "http://testserver/"),
        ("/\\evil.example", "http://testserver/"),
    ],
)
def test_safe_next_url_blocks_open_redirects(next_path: str | None, expected: str) -> None:
    assert safe_next_url(next_path, make_settings()) == expected
