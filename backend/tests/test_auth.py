"""OIDC token verification, role checks, and the full Authorization Code + PKCE flow
against the Keycloak-compatible dev IdP (in-process)."""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from .conftest import auth_header


def test_missing_token(client):
    assert client.get("/v1/me").status_code == 401


def test_wrong_audience(client, make_token):
    assert client.get("/v1/me", headers=auth_header(make_token(aud="other-app"))).status_code == 401


def test_wrong_issuer(client, make_token):
    assert (
        client.get("/v1/me", headers=auth_header(make_token(iss="https://evil.example/realms/x"))).status_code
        == 401
    )


def test_expired(client, make_token):
    assert client.get("/v1/me", headers=auth_header(make_token(exp_in=-120))).status_code == 401


def test_no_tenant_claim(client, make_token):
    assert client.get("/v1/me", headers=auth_header(make_token(tenant=None))).status_code == 403


def test_tampered_signature(client, make_token):
    t = make_token()
    h, p, s = t.split(".")
    bad = f"{h}.{p}.{s[:-4]}AAAA"
    assert client.get("/v1/me", headers=auth_header(bad)).status_code == 401


def test_me_and_role_hierarchy(client, make_token):
    me = client.get("/v1/me", headers=auth_header(make_token("ada", "acme", ["admin"]))).json()
    assert (
        me["tenant_slug"] == "acme" and me["tenant_name"] == "Acme Outdoor Co." and me["roles"] == ["admin"]
    )
    # admin implies supervisor
    assert (
        client.get("/v1/audit", headers=auth_header(make_token("ada", "acme", ["admin"]))).status_code == 200
    )
    assert (
        client.get("/v1/audit", headers=auth_header(make_token("alice", "acme", ["agent"]))).status_code
        == 403
    )


def test_full_pkce_flow_against_dev_idp(client, monkeypatch):
    """Browser-equivalent login: /auth -> form post -> code -> /token, then call the API
    with the access token, verified via the IdP's JWKS (no test key shortcut)."""
    from devidp import app as idp_module
    from supportpilot import auth

    idp = TestClient(idp_module.app)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {
        "client_id": "supportpilot-web",
        "redirect_uri": "http://localhost:3104/console/callback",
        "response_type": "code",
        "scope": "openid profile email",
        "state": "st123",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    base = "/realms/supportpilot/protocol/openid-connect"
    page = idp.get(f"{base}/auth", params=params)
    assert page.status_code == 200 and 'name="username"' in page.text
    assert (
        idp.post(f"{base}/auth", data={**params, "username": "sam", "password": "wrong"}).status_code == 401
    )
    r = idp.post(
        f"{base}/auth", data={**params, "username": "sam", "password": "sam-dev-pw"}, follow_redirects=False
    )
    assert r.status_code == 302
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["state"] == ["st123"]
    code = q["code"][0]
    # wrong verifier fails (PKCE), and the code is single-use
    bad = idp.post(
        f"{base}/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": "supportpilot-web",
            "redirect_uri": params["redirect_uri"],
            "code_verifier": "nope",
        },
    )
    assert bad.status_code == 400
    r = idp.post(
        f"{base}/auth", data={**params, "username": "sam", "password": "sam-dev-pw"}, follow_redirects=False
    )
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    tok = idp.post(
        f"{base}/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": "supportpilot-web",
            "redirect_uri": params["redirect_uri"],
            "code_verifier": verifier,
        },
    ).json()
    assert re.match(r"^[\w-]+\.[\w-]+\.[\w-]+$", tok["access_token"])

    # Verify through the JWKS endpoint, like production.
    import jwt as pyjwt

    jwks = idp.get(f"{base}/certs").json()

    def resolver(token):
        kid = pyjwt.get_unverified_header(token)["kid"]
        return pyjwt.PyJWK(next(k for k in jwks["keys"] if k["kid"] == kid)).key

    prev = auth._key_resolver["fn"]
    auth.set_key_resolver(resolver)
    try:
        me = client.get("/v1/me", headers=auth_header(tok["access_token"])).json()
    finally:
        auth.set_key_resolver(prev)
    assert me["username"] == "sam" and me["tenant_slug"] == "acme" and me["roles"] == ["supervisor"]
