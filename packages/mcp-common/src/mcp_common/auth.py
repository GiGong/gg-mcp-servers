"""Pick the localauth provider that AUTH_MODE asks for."""

from __future__ import annotations

import logging

from fastmcp.server.auth import AuthProvider

from localauth import PassphraseOAuthProvider, StaticBearerVerifier

from .settings import ServerSettings

logger = logging.getLogger(__name__)


def build_auth(settings: ServerSettings) -> AuthProvider | None:
    """Return the auth provider for FastMCP(auth=...), or None for AUTH_MODE=none."""
    if settings.auth_mode in {"oauth", "both"}:
        both = settings.auth_mode == "both"
        logger.info(
            "auth: built-in OAuth 2.1 (passphrase-gated) at %s%s",
            settings.public_url,
            " + static bearer token" if both else "",
        )
        return PassphraseOAuthProvider(
            base_url=settings.public_url,
            passphrase=settings.oauth_passphrase,
            signing_secret=settings.oauth_signing_secret,
            store_path=settings.oauth_store,
            access_token_ttl=settings.oauth_access_ttl,
            refresh_token_ttl=settings.oauth_refresh_ttl,
            server_label=settings.auth_page_label,
            page_subtitle=settings.auth_page_subtitle,
            static_bearer_token=settings.bearer_token if both else None,
        )
    if settings.auth_mode == "bearer":
        logger.info(
            "auth: static bearer token (%d chars); no OAuth routes", len(settings.bearer_token)
        )
        return StaticBearerVerifier(settings.bearer_token)
    logger.warning(
        "auth: DISABLED (AUTH_MODE=none) on %s. Do not expose this server publicly.",
        settings.host,
    )
    return None
