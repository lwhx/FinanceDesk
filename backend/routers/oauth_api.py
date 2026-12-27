"""OAuth discovery, owner consent, token service and authenticated administration."""
from html import escape
from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from .. import oauth
from ..oauth_activity import activity, record
from ..security import verify_password
from .deps import AppContext, browser_write, client_key, get_ctx, require_session, trusted_host

router = APIRouter()
COOKIE = "__Host-financedesk-consent"
SETTINGS = "/api/v1/settings/mcp/oauth"


def oauth_error(request, exc):
    headers = {"WWW-Authenticate": 'Basic realm="FinanceDesk"'} if exc.status == 401 else {}
    return JSONResponse({"error": exc.error}, status_code=exc.status, headers=headers)


class Registration(BaseModel):
    current_password: str = Field(min_length=1, max_length=500)
    redirect_uri: str | None = Field(max_length=512)


@router.get(SETTINGS, dependencies=[Depends(require_session)])
def settings(ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        row = conn.execute(select(oauth.clients).where(
            oauth.clients.c.client_id == oauth.CLIENT)).mappings().first()
        active = bool(oauth.client(conn, ctx))
    return {"client_id": oauth.CLIENT, "configured": bool(row), "active": active,
            "resource": ctx.current_origin() + "/mcp", "scope": row["default_scope"] if row else oauth.SCOPE,
            "scopes_supported": oauth.SCOPES,
            "redirect_uri": row["redirect_uri"] if row else oauth.CALLBACK}


def check_password(ctx, request, password):
    if not ctx.credential_limiter.allow(client_key(request)):
        raise HTTPException(429, "too_many_attempts")
    admin = ctx.settings_store.get_admin()
    if not admin or not password or len(password) > 500 or not verify_password(password, admin["password_hash"]):
        raise HTTPException(403, "invalid_current_password")


@router.post(SETTINGS, dependencies=[Depends(require_session), Depends(browser_write)])
def register(body: Registration, request: Request, ctx: AppContext = Depends(get_ctx)):
    check_password(ctx, request, body.current_password)
    if body.redirect_uri == "":
        raise oauth.OAuthError("invalid_redirect_uri")
    return {"client_secret": oauth.configure(ctx, body.redirect_uri)}


class ScopeSelection(BaseModel):
    current_password: str = Field(min_length=1, max_length=500)
    scopes: list[str] = Field(min_length=1, max_length=len(oauth.SCOPES))


@router.put(SETTINGS + "/scopes", dependencies=[Depends(require_session), Depends(browser_write)])
def select_scopes(body: ScopeSelection, request: Request, ctx: AppContext = Depends(get_ctx)):
    check_password(ctx, request, body.current_password)
    try:
        scope = " ".join(oauth.normalize(body.scopes))
    except ValueError:
        raise oauth.OAuthError("invalid_scope") from None
    with ctx.engine.begin() as conn:
        result = conn.execute(update(oauth.clients).where(
            oauth.clients.c.client_id == oauth.CLIENT).values(default_scope=scope))
        if not result.rowcount:
            raise oauth.OAuthError("oauth_unavailable", 404)
    return {"scope": scope}


def active(ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        cfg = oauth.client(conn, ctx)
    if not cfg:
        raise oauth.OAuthError("oauth_unavailable", 404)
    return cfg


@router.get(SETTINGS + "/activity", dependencies=[Depends(require_session)])
def oauth_activity(ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        result = activity(conn)
        actors = {"oauth:" + grant["ref"] for grant in result["grants"]}
        usage = ctx.usage.snapshot(conn, actors)
        for grant in result["grants"]:
            grant["usage"] = usage.get("oauth:" + grant["ref"], {})
        return result


@router.post(SETTINGS + "/grants/{grant_ref}/revoke",
             dependencies=[Depends(require_session), Depends(browser_write)])
def disconnect(grant_ref: str, ctx: AppContext = Depends(get_ctx)):
    oauth.disconnect(ctx, grant_ref)
    return {"success": True}


@router.head("/.well-known/oauth-protected-resource")
@router.head("/.well-known/oauth-protected-resource/mcp")
@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def resource(cfg=Depends(active)):
    issuer = cfg["issuer"]
    return {"resource": issuer + "/mcp", "authorization_servers": [issuer],
            "scopes_supported": cfg["default_scope"].split(), "bearer_methods_supported": ["header"]}


@router.head("/.well-known/oauth-authorization-server")
@router.get("/.well-known/oauth-authorization-server")
def metadata(cfg=Depends(active)):
    issuer = cfg["issuer"]
    return {"issuer": issuer, "authorization_endpoint": issuer + "/oauth/authorize",
            "token_endpoint": issuer + "/oauth/token", "revocation_endpoint": issuer + "/oauth/revoke",
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
            "revocation_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
            "authorization_response_iss_parameter_supported": True,
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "response_types_supported": ["code"], "code_challenge_methods_supported": ["S256"],
            "scopes_supported": [*oauth.SCOPES, "offline_access"]}


def parameters(raw):
    if len(raw) > 16384:
        raise oauth.OAuthError("invalid_request")
    try:
        # parse_qsl normally drops blank values. Do not silently accept blank resources.
        pairs = parse_qsl(raw.decode("ascii"), keep_blank_values=True, errors="strict", max_num_fields=32)
    except ValueError:
        raise oauth.OAuthError("invalid_request") from None
    if len(dict(pairs)) != len(pairs):
        raise oauth.OAuthError("invalid_request")
    return dict(pairs)


async def form(request: Request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
        raise oauth.OAuthError("invalid_request")
    return parameters(await request.body())


def throttle(request: Request, ctx: AppContext = Depends(get_ctx)):
    if not ctx.oauth_limiter.allow(client_key(request)):
        raise oauth.OAuthError("temporarily_unavailable", 429)


@router.get("/oauth/authorize", dependencies=[Depends(throttle)])
def authorize(request: Request, cfg=Depends(active), ctx: AppContext = Depends(get_ctx)):
    if trusted_host(request).lower() != urlsplit(cfg["issuer"]).netloc.lower():
        raise oauth.OAuthError("invalid_request")
    params = parameters(request.scope["query_string"])
    tx, cookie = oauth.start(ctx, cfg, params)
    requested = oauth.validate_target(cfg, params)
    permissions = "".join(f"<li>{escape(oauth.SCOPES[name])}</li>"
                          for name in requested.split() if name in oauth.SCOPES)
    page = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>FinanceDesk · ChatGPT 授权</title>
    <style>body{{background:#eef3f8;color:#183047;font:16px/1.7 system-ui;margin:0}}
    main{{max-width:420px;margin:8vh auto;background:white;border-radius:16px;padding:2rem}}
    h1{{font-size:1.4rem}}small{{overflow-wrap:anywhere}}input,button{{padding:12px;border-radius:8px;
    border:1px solid #ccd6de;font:inherit}}input{{display:block;width:100%;box-sizing:border-box;margin:8px 0 20px}}
    button{{cursor:pointer}}button:first-of-type{{background:#12634e;color:white}}</style>
    <main><strong>FinanceDesk</strong><h1>允许 ChatGPT 使用以下权限？</h1>
    <small>{escape(cfg['issuer'])}/mcp · {escape(requested)}</small><ul>{permissions}</ul>
    <p>{"本次请求与新连接默认权限不同，请逐项核实额外权限。" if set(requested.split()) - {"offline_access"} != set(cfg["default_scope"].split()) else "本次请求与新连接默认权限一致。"}
    {"含写入权限，请确认允许此连接提交数据。" if any(s.endswith((".write", ".sync")) for s in requested.split()) else "本次仅申请读取权限。"}</p>
    <p>请核对以上范围。授权后可自动续期，无法下单或改写交易账本。可在 MCP 设置中撤销授权。</p>
    <form method="post" action="/oauth/authorize"><input type="hidden" name="tx" value="{tx}">
    <label>FinanceDesk 管理员密码<input name="password" type="password" maxlength="500"
    autocomplete="current-password" required></label>
    <button name="decision" value="allow">确认授权</button>
    <button name="decision" value="deny" formnovalidate>取消</button></form></main></html>"""
    response = HTMLResponse(page, headers={"Content-Security-Policy":
        "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'self' https://chatgpt.com"})
    response.set_cookie(COOKIE, cookie, max_age=oauth.FORM_TTL, secure=True, httponly=True, samesite="lax")
    return response


@router.post("/oauth/authorize", dependencies=[Depends(throttle)])
def consent(request: Request, data=Depends(form), cfg=Depends(active), ctx: AppContext = Depends(get_ctx)):
    cookie = request.cookies.get(COOKIE)
    if (request.headers.get("origin") != cfg["issuer"] or not cookie or not data.get("tx")
            or data.get("decision") not in ("allow", "deny")):
        raise oauth.OAuthError("invalid_request", 403)
    allow = data["decision"] == "allow"
    if allow:
        check_password(ctx, request, data.get("password"))
    result = oauth.approve(ctx, cfg, data["tx"], cookie, allow)
    response = RedirectResponse(cfg["redirect_uri"] + "?" + urlencode(result), 303)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax")
    return response


def authenticated(request: Request, cfg=Depends(active), data=Depends(form), _=Depends(throttle)):
    if len(request.headers.getlist("authorization")) > 1:
        raise oauth.OAuthError("invalid_client", 401)
    oauth.authenticate(cfg, request.headers.get("authorization"), data)
    return cfg, data


@router.post("/oauth/token")
def token(auth=Depends(authenticated), ctx: AppContext = Depends(get_ctx)):
    cfg, data = auth
    try:
        return oauth.exchange(ctx, cfg, data)
    except oauth.OAuthError as exc:
        # Failed exchange transactions have rolled back. Only record attempts
        # from the authenticated client, never secrets or the submitted body.
        if data.get("grant_type") == "refresh_token":
            with ctx.engine.begin() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                if oauth.client(conn, ctx) == cfg:
                    record(conn, "refresh_failed", error=exc.error)
        raise


@router.post("/oauth/revoke")
def revoke(auth=Depends(authenticated), ctx: AppContext = Depends(get_ctx)):
    cfg, data = auth
    oauth.revoke(ctx, cfg, data.get("token"))
    return Response(status_code=200)
