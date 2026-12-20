# ADR 0004 — Authentication and sessions

**Status:** accepted · 2026-12

## Decision
- Login via generic **OIDC** (Authlib), Google preconfigured. Any OIDC provider can be configured.
- `ALLOWED_EMAILS` (comma-separated) gates who may log in. Further members are invited by an admin.
- The **first user** to log in creates the household and becomes **admin**.
- Optional **local admin password** (argon2 hash in config) as a break-glass login.
- After authentication the app issues its **own session**: a random token, stored hashed in the
  `sessions` table, sent as an httpOnly, SameSite=Lax cookie (Secure in production). Native clients (v2)
  will receive the same token as a bearer token. Provider tokens are discarded after login.
- In production the `web` container serves the app and proxies `/api`, so the browser sees one origin.

## Consequences
- Logout and revocation are immediate (delete the session row).
- Self-hosters must create their own Google OAuth client; docs cover redirect URIs and HTTPS.
