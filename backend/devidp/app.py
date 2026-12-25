"""DEV-ONLY OIDC provider that mimics Keycloak's URL layout (port 8304).

Why this exists: the target is Keycloak in docker-compose. On machines without Docker
we still want to exercise the *real* SSO path (Authorization Code + PKCE, RS256 tokens,
JWKS verification), so this tiny IdP reads the same realm export Keycloak imports
(`deploy/keycloak/realm-supportpilot.json`) and serves the same endpoints:

    /realms/supportpilot/.well-known/openid-configuration
    /realms/supportpilot/protocol/openid-connect/{auth,token,certs,userinfo,logout}

The API cannot tell the difference: it only talks standard OIDC. Never deploy this.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import secrets
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

ROOT = Path(__file__).resolve().parents[2]
REALM_FILE = Path(os.getenv("DEVIDP_REALM_FILE", ROOT / "deploy" / "keycloak" / "realm-supportpilot.json"))
KEY_FILE = Path(os.getenv("DEVIDP_KEY_FILE", ROOT / ".data" / "devidp-key.pem"))
PUBLIC_URL = os.getenv("DEVIDP_PUBLIC_URL", "http://localhost:8304").rstrip("/")

realm = json.loads(REALM_FILE.read_text("utf-8"))
REALM = realm["realm"]
ISSUER = f"{PUBLIC_URL}/realms/{REALM}"
CLIENTS = {c["clientId"]: c for c in realm["clients"]}
USERS = {u["username"]: u for u in realm["users"]}


def _load_key() -> rsa.RSAPrivateKey:
    if KEY_FILE.exists():
        return serialization.load_pem_private_key(KEY_FILE.read_bytes(), password=None)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    return key


KEY = _load_key()
KID = hashlib.sha256(
    KEY.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
).hexdigest()[:16]
CODES: dict[str, dict] = {}

app = FastAPI(title="SupportPilot DEV IdP (Keycloak-compatible)")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3104"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
P = f"/realms/{REALM}/protocol/openid-connect"


def _b64(n: int) -> str:
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


@app.get(f"/realms/{REALM}/.well-known/openid-configuration")
def discovery():
    return {
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/protocol/openid-connect/auth",
        "token_endpoint": f"{ISSUER}/protocol/openid-connect/token",
        "jwks_uri": f"{ISSUER}/protocol/openid-connect/certs",
        "userinfo_endpoint": f"{ISSUER}/protocol/openid-connect/userinfo",
        "end_session_endpoint": f"{ISSUER}/protocol/openid-connect/logout",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code"],
        "code_challenge_methods_supported": ["S256"],
        "id_token_signing_alg_values_supported": ["RS256"],
        "scopes_supported": ["openid", "profile", "email"],
    }


@app.get(f"{P}/certs")
def certs():
    pub = KEY.public_key().public_numbers()
    return {
        "keys": [{"kty": "RSA", "use": "sig", "alg": "RS256", "kid": KID, "n": _b64(pub.n), "e": _b64(pub.e)}]
    }


def _check_client(client_id: str, redirect_uri: str) -> dict:
    c = CLIENTS.get(client_id)
    if not c or redirect_uri not in c.get("redirectUris", []):
        raise HTTPException(400, "invalid client_id or redirect_uri")
    return c


LOGIN_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Sign in · SupportPilot</title>
<style>body{{font-family:system-ui;background:#f4f5f7;display:grid;place-items:center;height:100vh;margin:0}}
form{{background:#fff;padding:32px;border-radius:12px;box-shadow:0 2px 12px #0001;width:320px}}
input{{width:100%;padding:10px;margin:6px 0 14px;border:1px solid #ccd;border-radius:6px;box-sizing:border-box}}
button{{width:100%;padding:10px;background:#3b5bdb;color:#fff;border:0;border-radius:6px;font-weight:600}}
.dev{{font-size:12px;color:#a61e4d;margin-bottom:12px}} .err{{color:#c92a2a}} table{{font-size:12px;width:100%}}</style></head>
<body><form method="post">
<h2>Sign in to {realm}</h2><div class="dev">DEV IdP (Keycloak-compatible). Local development only.</div>
<div class="err">{error}</div>
<label>Username<input name="username" id="username" autofocus></label>
<label>Password<input name="password" id="password" type="password"></label>
{hidden}<button type="submit" id="kc-login">Sign in</button>
<p style="font-size:12px;color:#666">Seeded test users (see deploy/keycloak/realm-supportpilot.json): alice (agent, acme), sam (supervisor, acme), ada (admin, acme), bob (supervisor, globex).</p>
</form></body></html>"""


def _hidden(params: dict) -> str:
    return "".join(
        f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">' for k, v in params.items()
    )


AUTH_PARAMS = (
    "client_id",
    "redirect_uri",
    "response_type",
    "scope",
    "state",
    "nonce",
    "code_challenge",
    "code_challenge_method",
)


@app.get(f"{P}/auth", response_class=HTMLResponse)
def auth_page(request: Request):
    q = dict(request.query_params)
    _check_client(q.get("client_id", ""), q.get("redirect_uri", ""))
    if (
        q.get("response_type") != "code"
        or q.get("code_challenge_method") != "S256"
        or not q.get("code_challenge")
    ):
        raise HTTPException(400, "only response_type=code with PKCE S256 is supported")
    return LOGIN_PAGE.format(
        realm=html.escape(realm.get("displayName", REALM)),
        error="",
        hidden=_hidden({k: q[k] for k in AUTH_PARAMS if k in q}),
    )


@app.post(f"{P}/auth")
async def auth_submit(request: Request):
    form = dict(await request.form())
    params = {k: form[k] for k in AUTH_PARAMS if k in form}
    _check_client(params.get("client_id", ""), params.get("redirect_uri", ""))
    user = USERS.get(form.get("username", ""))
    pw_ok = user and any(
        c["type"] == "password" and secrets.compare_digest(c["value"], form.get("password", ""))
        for c in user.get("credentials", [])
    )
    if not pw_ok:
        return HTMLResponse(
            LOGIN_PAGE.format(realm=REALM, error="Invalid username or password.", hidden=_hidden(params)), 401
        )
    code = secrets.token_urlsafe(24)
    CODES[code] = {**params, "username": user["username"], "exp": time.time() + 60}
    sep = "&" if "?" in params["redirect_uri"] else "?"
    return RedirectResponse(
        f"{params['redirect_uri']}{sep}{urlencode({'code': code, 'state': params.get('state', ''), 'session_state': uuid.uuid4().hex})}",
        302,
    )


def _tokens(username: str, client_id: str, nonce: str | None) -> dict:
    u = USERS[username]
    now = int(time.time())
    base = {
        "iss": ISSUER,
        "sub": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{REALM}/{username}")),
        "iat": now,
        "exp": now + realm.get("accessTokenLifespan", 900),
        "azp": client_id,
        "preferred_username": username,
        "name": f"{u.get('firstName', '')} {u.get('lastName', '')}".strip(),
        "email": u.get("email"),
        "email_verified": u.get("emailVerified", False),
        "tenant": (u.get("attributes", {}).get("tenant") or [None])[0],
    }
    access = {
        **base,
        "aud": ["supportpilot-api", "account"],
        "typ": "Bearer",
        "scope": "openid profile email",
        "realm_access": {"roles": u.get("realmRoles", [])},
        "jti": uuid.uuid4().hex,
    }
    idt = {**base, "aud": client_id, "typ": "ID", **({"nonce": nonce} if nonce else {})}
    h = {"kid": KID}
    return {
        "access_token": jwt.encode(access, KEY, "RS256", headers=h),
        "id_token": jwt.encode(idt, KEY, "RS256", headers=h),
        "token_type": "Bearer",
        "expires_in": realm.get("accessTokenLifespan", 900),
        "scope": "openid profile email",
    }


@app.post(f"{P}/token")
def token(
    grant_type: str = Form(...),
    code: str = Form(...),
    redirect_uri: str = Form(...),
    client_id: str = Form(...),
    code_verifier: str = Form(...),
):
    entry = CODES.pop(code, None)  # single use
    err = None
    if grant_type != "authorization_code" or not entry or entry["exp"] < time.time():
        err = "invalid or expired code"
    elif entry["client_id"] != client_id or entry["redirect_uri"] != redirect_uri:
        err = "client/redirect mismatch"
    else:
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest()).rstrip(b"=").decode()
        )
        if not secrets.compare_digest(challenge, entry["code_challenge"]):
            err = "PKCE verification failed"
    if err:
        return JSONResponse({"error": "invalid_grant", "error_description": err}, 400)
    return _tokens(entry["username"], client_id, entry.get("nonce"))


@app.get(f"{P}/userinfo")
def userinfo(request: Request):
    tok = request.headers.get("Authorization", "")[7:]
    try:
        claims = jwt.decode(
            tok, KEY.public_key(), algorithms=["RS256"], audience="supportpilot-api", issuer=ISSUER
        )
    except jwt.PyJWTError as e:
        raise HTTPException(401, str(e)) from e
    return {k: claims.get(k) for k in ("sub", "preferred_username", "name", "email", "tenant")}


@app.get(f"{P}/logout")
def logout(post_logout_redirect_uri: str | None = None, client_id: str | None = None):
    allowed = post_logout_redirect_uri and post_logout_redirect_uri.startswith("http://localhost:3104/")
    return RedirectResponse(post_logout_redirect_uri if allowed else "http://localhost:3104/", 302)
