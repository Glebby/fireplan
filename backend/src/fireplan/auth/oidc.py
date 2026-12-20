"""OIDC provider registry (ADR 0004)."""

from __future__ import annotations

from authlib.integrations.starlette_client import OAuth

from fireplan.config import Settings
from fireplan.schemas import OidcProvider

GOOGLE_METADATA_URL = "https://accounts.google.com/.well-known/openid-configuration"
_CLIENT_KWARGS = {"scope": "openid email profile", "code_challenge_method": "S256"}


def build_oauth(settings: Settings) -> tuple[OAuth, list[OidcProvider]]:
    oauth = OAuth()
    providers: list[OidcProvider] = []

    if settings.google_client_id and settings.google_client_secret:
        oauth.register(
            "google",
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret.get_secret_value(),
            server_metadata_url=GOOGLE_METADATA_URL,
            client_kwargs=_CLIENT_KWARGS,
        )
        providers.append(OidcProvider(id="google", name="Google"))

    if settings.oidc_issuer and settings.oidc_client_id and settings.oidc_client_secret:
        oauth.register(
            "oidc",
            client_id=settings.oidc_client_id,
            client_secret=settings.oidc_client_secret.get_secret_value(),
            server_metadata_url=settings.oidc_issuer.rstrip("/")
            + "/.well-known/openid-configuration",
            client_kwargs=_CLIENT_KWARGS,
        )
        providers.append(OidcProvider(id="oidc", name=settings.oidc_name))

    return oauth, providers
