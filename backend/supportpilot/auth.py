"""OIDC bearer-token authentication and role-based authorization for staff endpoints.

The web console does Authorization Code + PKCE against the IdP (Keycloak locally; the
customer's Okta / Entra ID in production) and sends the access token. We verify it here:
signature against the IdP's JWKS, issuer, audience, expiry. Tenant and roles come from
claims the IdP adds:
    tenant                -> user attribute mapped into the token (e.g. "acme")
    realm_access.roles    -> Keycloak realm roles (agent / supervisor / admin)
The tenant claim is authoritative: staff can never pick a tenant via the URL.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, Request

from . import db
from .config import get_settings

ROLE_ORDER = ("agent", "supervisor", "admin")


@dataclass
class Principal:
    sub: str
    username: str
    name: str
    email: str
    tenant_slug: str
    tenant_id: str
    roles: list[str]

    def has(self, role: str) -> bool:
        # admin implies supervisor implies agent
        return any(ROLE_ORDER.index(r) >= ROLE_ORDER.index(role) for r in self.roles if r in ROLE_ORDER)


@lru_cache
def _jwks_client(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=300)


# Tests replace this with a function returning a static public key.
def signing_key_for(token: str):
    s = get_settings()
    url = s.oidc_jwks_url or f"{s.oidc_issuer.rstrip('/')}/protocol/openid-connect/certs"
    return _jwks_client(url).get_signing_key_from_jwt(token).key


_key_resolver = {"fn": signing_key_for}


def set_key_resolver(fn) -> None:
    _key_resolver["fn"] = fn


def verify_token(token: str) -> dict:
    s = get_settings()
    try:
        key = _key_resolver["fn"](token)
        return jwt.decode(
            token, key, algorithms=["RS256"], audience=s.oidc_audience, issuer=s.oidc_issuer,
            options={"require": ["exp", "iat", "iss", "sub"]}, leeway=30,
        )
    except jwt.PyJWTError as e:
        raise HTTPException(401, f"invalid token: {e}") from e
    except Exception as e:  # JWKS unreachable, etc.
        raise HTTPException(401, f"token verification failed: {type(e).__name__}") from e


def current_principal(request: Request) -> Principal:
    auth = request.headers.get("Authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(401, "missing bearer token")
    claims = verify_token(auth[7:].strip())
    slug = claims.get("tenant")
    if not slug:
        raise HTTPException(403, "token has no tenant claim")
    tenant_id = db.resolve_tenant(slug)
    if not tenant_id:
        raise HTTPException(403, "unknown tenant")
    roles = [r for r in claims.get("realm_access", {}).get("roles", []) if r in ROLE_ORDER]
    return Principal(sub=claims["sub"], username=claims.get("preferred_username", claims["sub"]),
                     name=claims.get("name", ""), email=claims.get("email", ""), tenant_slug=slug,
                     tenant_id=str(tenant_id), roles=roles)


def require(role: str):
    def dep(p: Principal = Depends(current_principal)) -> Principal:
        if not p.has(role):
            raise HTTPException(403, f"requires role: {role}")
        return p

    return dep
