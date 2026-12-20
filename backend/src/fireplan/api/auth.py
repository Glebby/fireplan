from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import structlog
from authlib.integrations.starlette_client import OAuthError
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from fireplan.api.me import build_me
from fireplan.auth.deps import (
    SettingsDep,
    clear_session_cookie,
    session_token_from_request,
    set_session_cookie,
)
from fireplan.auth.service import LoginNotAllowed, create_session, resolve_login, revoke_session
from fireplan.config import Settings
from fireplan.db import DbSession
from fireplan.schemas import AuthProviders, LocalLoginRequest, MeOut
from fireplan.security.passwords import verify_password

router = APIRouter(prefix="/auth", tags=["auth"])
log = structlog.get_logger("fireplan.auth")


def safe_next_url(next_path: str | None, settings: Settings) -> str:
    """Only same-app relative paths are allowed, to avoid open redirects."""
    base = settings.frontend_url.rstrip("/")
    if not next_path or not next_path.startswith("/") or next_path.startswith(("//", "/\\")):
        return base + "/"
    return base + next_path


def _login_error_redirect(settings: Settings, error: str) -> RedirectResponse:
    url = settings.frontend_url.rstrip("/") + "/login?" + urlencode({"error": error})
    return RedirectResponse(url, status_code=status.HTTP_302_FOUND)


@router.get("/providers")
async def providers(request: Request, settings: SettingsDep) -> AuthProviders:
    return AuthProviders(
        oidc=request.app.state.oidc_providers, local_enabled=settings.local_login_enabled
    )


@router.get(
    "/login/{provider}",
    response_class=RedirectResponse,
    status_code=status.HTTP_302_FOUND,
    summary="Start OIDC login (browser navigation, not fetch)",
)
async def login(
    provider: str, request: Request, settings: SettingsDep, next: str | None = None
) -> Any:
    client = request.app.state.oauth.create_client(provider)
    if client is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown login provider")
    request.session["next"] = safe_next_url(next, settings)
    redirect_uri = f"{settings.public_url.rstrip('/')}/api/auth/callback/{provider}"
    return await client.authorize_redirect(request, redirect_uri)


@router.get(
    "/callback/{provider}",
    response_class=RedirectResponse,
    status_code=status.HTTP_302_FOUND,
    summary="OIDC redirect target",
)
async def callback(provider: str, request: Request, db: DbSession, settings: SettingsDep) -> Any:
    client = request.app.state.oauth.create_client(provider)
    if client is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown login provider")

    try:
        token = await client.authorize_access_token(request)
    except OAuthError as exc:
        log.warning("oidc_error", provider=provider, error=exc.error)
        return _login_error_redirect(settings, "oidc")

    info = token.get("userinfo") or await client.userinfo(token=token)
    email = info.get("email")
    if not email or info.get("email_verified") is False:
        return _login_error_redirect(settings, "unverified_email")

    try:
        user = await resolve_login(db, settings, email=email, name=info.get("name"))
    except LoginNotAllowed:
        await db.rollback()
        log.info("login_denied", provider=provider)
        return _login_error_redirect(settings, "not_allowed")

    session_token = await create_session(
        db, settings, user, user_agent=request.headers.get("user-agent")
    )
    await db.commit()
    log.info("login", provider=provider, user_id=str(user.id))

    next_url = request.session.pop("next", None) or safe_next_url(None, settings)
    response = RedirectResponse(next_url, status_code=status.HTTP_302_FOUND)
    set_session_cookie(response, session_token, settings)
    return response


@router.post("/local", responses={401: {"description": "Invalid credentials"}})
async def local_login(
    body: LocalLoginRequest,
    request: Request,
    response: Response,
    db: DbSession,
    settings: SettingsDep,
) -> MeOut:
    if not settings.local_login_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Local login is disabled")

    assert settings.local_admin_password_hash is not None
    email_ok = body.email.lower() == settings.local_admin_email
    password_ok = verify_password(
        settings.local_admin_password_hash.get_secret_value(), body.password
    )
    if not (email_ok and password_ok):
        log.info("local_login_failed")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")

    # The local admin is implicitly allowed, even if not in FIREPLAN_ALLOWED_EMAILS.
    allowed = settings.model_copy(
        update={"allowed_emails": [*settings.allowed_emails, body.email.lower()]}
    )
    try:
        user = await resolve_login(db, allowed, email=body.email, name=None)
    except LoginNotAllowed as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "User is deactivated") from exc

    token = await create_session(db, settings, user, user_agent=request.headers.get("user-agent"))
    await db.commit()
    log.info("login", provider="local", user_id=str(user.id))
    set_session_cookie(response, token, settings)
    return await build_me(db, user.id)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, db: DbSession, settings: SettingsDep) -> Response:
    token = session_token_from_request(request)
    if token:
        await revoke_session(db, token)
        await db.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookie(response, settings)
    return response
