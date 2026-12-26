"""Single pre-registered confidential client for the scoped /mcp resource."""
import base64
import hashlib
import re
import secrets
import time
from contextlib import contextmanager
from urllib.parse import unquote_plus

from sqlalchemy import delete, insert, select, update

from .db import oauth_clients as clients, oauth_credentials as creds
from .mcp_permissions import DEFAULT_SCOPE, SCOPES, normalize
from .security import token_hash
from .oauth_activity import record, reference

CLIENT = "financedesk-chatgpt"
CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect"
SCOPE = DEFAULT_SCOPE
ACCESS_TTL = 3600
REFRESH_TTL = 90 * 86400
FORM_TTL = 600
CODE_TTL = 120


class OAuthError(Exception):
    def __init__(self, error, status=400):
        self.error = error
        self.status = status
        super().__init__(error)


def client(conn, ctx):
    row = conn.execute(select(clients).where(clients.c.client_id == CLIENT)).mappings().first()
    if row and row["issuer"] == ctx.current_origin() and ctx.settings_store.snapshot().mcp.enabled:
        return row
    return None


def configure(ctx, redirect_uri):
    issuer = ctx.current_origin()
    secret = secrets.token_urlsafe(32) if redirect_uri else None
    if redirect_uri:
        if not issuer.startswith("https://") or not issuer.isascii():
            raise OAuthError("oauth_https_required")
        if redirect_uri != CALLBACK and not re.fullmatch(
            r"https://chatgpt\.com/connector/oauth/[A-Za-z0-9_-]{1,200}", redirect_uri
        ):
            raise OAuthError("invalid_redirect_uri")
    with ctx.engine.begin() as conn:
        # A change of client configuration always invalidates every old grant.
        conn.execute(delete(creds))
        conn.execute(delete(clients))
        record(conn, "configured" if secret else "disabled")
        if secret:
            conn.execute(insert(clients).values(client_id=CLIENT, issuer=issuer,
                redirect_uri=redirect_uri, secret_hash=token_hash(secret)))
    return secret


def challenge(ctx):
    with ctx.engine.connect() as conn:
        cfg = client(conn, ctx)
    if not cfg:
        return "Bearer"
    url = cfg["issuer"] + "/.well-known/oauth-protected-resource/mcp"
    scope = cfg["default_scope"]
    return f'Bearer resource_metadata="{url}", scope="{scope}"'


def access_identity(ctx, digest):
    with ctx.engine.begin() as conn:
        if not client(conn, ctx):
            return None
        row = conn.execute(select(creds.c.family, creds.c.scope, creds.c.expires).where(
            creds.c.digest == digest, creds.c.kind == "access",
            creds.c.expires > int(time.time())
        )).first()
        if not row:
            return None
        try:
            scopes = normalize(row.scope.split(), oauth=True)
        except ValueError:
            return None
        record(conn, "access", row.family, expires=row.expires, access_scope=" ".join(scopes))
        return {"id": None, "name": "ChatGPT OAuth", "scopes": scopes,
                "actor": "oauth:" + reference(row.family)}


@contextmanager
def transaction(ctx, expected):
    # Serialize single-use exchanges, revocation and client replacement on SQLite.
    with ctx.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        if client(conn, ctx) != expected:
            raise OAuthError("invalid_grant")
        now = int(time.time())
        for family in conn.scalars(select(creds.c.family).where(
                creds.c.kind == "refresh", creds.c.expires <= now)):
            record(conn, "expired", family)
        conn.execute(delete(creds).where(creds.c.expires <= now))
        yield conn, now


def add(conn, value, kind, family, expires, scope, **extra):
    conn.execute(insert(creds).values(digest=token_hash(value), kind=kind, family=family,
                                      expires=expires, scope=scope, **extra))


def lookup(conn, value, kind):
    row = conn.execute(select(creds).where(creds.c.digest == token_hash(value),
                                           creds.c.kind == kind)).mappings().first()
    if row is None:
        raise OAuthError("invalid_grant")
    return row


def validate_target(cfg, params):
    # Like EdgeOne, omission defaults to our only resource. Never accept another one.
    if params.get("resource", cfg["issuer"] + "/mcp") != cfg["issuer"] + "/mcp":
        raise OAuthError("invalid_target")
    try:
        return " ".join(normalize(params.get("scope", cfg["default_scope"]).split(), oauth=True))
    except ValueError:
        raise OAuthError("invalid_scope") from None


def start(ctx, cfg, params):
    scope = validate_target(cfg, params)
    if (params.get("client_id") != CLIENT or params.get("redirect_uri") != cfg["redirect_uri"]
            or params.get("response_type") != "code" or not 1 <= len(params.get("state", "")) <= 2048
            or params.get("code_challenge_method") != "S256"
            or not re.fullmatch(r"[a-zA-Z0-9_-]{43}", params.get("code_challenge", ""))):
        raise OAuthError("invalid_request")
    tx, cookie = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with transaction(ctx, cfg) as (conn, now):
        add(conn, tx + "." + cookie, "form", secrets.token_hex(16), now + FORM_TTL,
            scope, challenge=params["code_challenge"], state=params["state"])
    return tx, cookie


def approve(ctx, cfg, tx, cookie, allow):
    with transaction(ctx, cfg) as (conn, now):
        row = lookup(conn, tx + "." + cookie, "form")
        conn.execute(delete(creds).where(creds.c.digest == row["digest"]))
        result = {"iss": cfg["issuer"], "state": row["state"]}
        if allow:
            code = secrets.token_urlsafe(32)
            add(conn, code, "code", row["family"], now + CODE_TTL,
                row["scope"], challenge=row["challenge"])
            result["code"] = code
        else:
            result["error"] = "access_denied"
        return result


def authenticate(cfg, auth, params):
    ident, secret = params.get("client_id"), params.get("client_secret")
    if auth:
        try:
            scheme, encoded = auth.split(" ", 1)
            raw = base64.b64decode(encoded, validate=True).decode("utf-8")
            name, password = raw.split(":", 1)
            name = unquote_plus(name)
            if scheme.lower() != "basic" or secret is not None or ident not in (None, name):
                raise ValueError
            ident, secret = name, unquote_plus(password)
        except ValueError:
            raise OAuthError("invalid_client", 401) from None
    if ident != CLIENT or not secret or not secrets.compare_digest(token_hash(secret), cfg["secret_hash"]):
        raise OAuthError("invalid_client", 401)


def exchange(ctx, cfg, params):
    scope = validate_target(cfg, params)
    grant = params.get("grant_type")
    if grant not in ("authorization_code", "refresh_token"):
        raise OAuthError("unsupported_grant_type")
    with transaction(ctx, cfg) as (conn, now):
        if grant == "authorization_code":
            row = lookup(conn, params.get("code", ""), "code")
            verifier = params.get("code_verifier", "")
            if (params.get("redirect_uri") != cfg["redirect_uri"]
                    or not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier)):
                raise OAuthError("invalid_grant")
            digest = hashlib.sha256(verifier.encode()).digest()
            proof = base64.urlsafe_b64encode(digest).decode().rstrip("=")
            if not secrets.compare_digest(proof, row["challenge"]):
                raise OAuthError("invalid_grant")
            conn.execute(delete(creds).where(creds.c.digest == row["digest"]))
            refresh = secrets.token_urlsafe(32)
            add(conn, refresh, "refresh", row["family"], now + REFRESH_TTL,
                scope if "scope" in params else row["scope"])
        else:
            # Confidential client authenticates every renewal. Stable refresh token
            # allows concurrent renewals and retries after a lost HTTP response.
            refresh = params.get("refresh_token", "")
            row = lookup(conn, refresh, "refresh")
            conn.execute(update(creds).where(creds.c.digest == row["digest"]).values(
                expires=now + REFRESH_TTL))
        if "scope" not in params:
            scope = row["scope"]
        if not set(scope.split()) <= set(row["scope"].split()):
            raise OAuthError("invalid_scope")
        access = secrets.token_urlsafe(32)
        add(conn, access, "access", row["family"], now + ACCESS_TTL, scope)
        record(conn, "issued" if grant == "authorization_code" else "refreshed",
               row["family"], expires=now + REFRESH_TTL)
        return {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_TTL,
                "scope": scope, "refresh_token": refresh}


def revoke(ctx, cfg, token):
    if not token:
        raise OAuthError("invalid_request")
    with transaction(ctx, cfg) as (conn, _):
        family = conn.execute(select(creds.c.family).where(
            creds.c.digest == token_hash(token), creds.c.kind.in_(["access", "refresh"])
        )).scalar_one_or_none()
        if family:
            conn.execute(delete(creds).where(creds.c.family == family))
            record(conn, "revoked", family)


def disconnect(ctx, grant_ref):
    with ctx.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        families = conn.scalars(select(creds.c.family).where(creds.c.kind == "refresh"))
        family = next((f for f in families if reference(f) == grant_ref), None)
        if not family:
            raise OAuthError("grant_not_found", 404)
        conn.execute(delete(creds).where(creds.c.family == family))
        record(conn, "revoked", family)
