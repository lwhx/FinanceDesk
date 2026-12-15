import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response, HTTPException, Depends, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from sqlalchemy import and_, select, insert, delete, desc, func, tuple_, case
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import OperationalError
from starlette.staticfiles import StaticFiles
from starlette.routing import Route

from . import __version__
from .db import make_engine, reports, versions, stock_refs, calendar, sessions, logs
from .schemas import DailyReport, SH
from .portfolio import (TradeInput, VoidInput, LedgerError, add_trade, void_trade,
                        list_trades, portfolio, snapshot_history)
from .archive import publish
from .security import token_hash, LoginLimiter
from .settings import SettingsStore, SettingsError
from .mcp_settings import MCPSettings, MCPInput, TokenInput, TokenCheck
from .mcp_gateway import MCPGateway
from .webdav_settings import (WebdavInput, initialize_webdav, runtime_state,
                              public_settings, save_settings, test_connection, export_key)
from .backup_scheduler import BackupManager
from .monitoring import Monitor
from .monitor_settings import (MonitorInput, initialize_monitor, runtime_state as monitor_state,
    public_settings as public_monitor_settings, save_settings as save_monitor_settings)
from .observations import verify_observations
from .period_reports import build_period_report
from .backtest import (DatasetInput, CSVInput, RunInput, parse_csv, import_dataset,
                       dataset_list, run_backtest, run_list, run_detail)

MAX_BODY = 4 * 1024 * 1024
COOKIE = "financedesk_session"

class LimitBody:
    def __init__(self, app, limit=MAX_BODY):
        self.app, self.limit = app, limit
    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            msg = await receive()
            if msg["type"] == "http.disconnect":
                return
            body.extend(msg.get("body", b""))
            if len(body) > self.limit:
                return await JSONResponse({"detail":"payload_too_large"}, 413)(scope, receive, send)
            if not msg.get("more_body"):
                break
        sent = False
        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type":"http.request", "body":bytes(body), "more_body":False}
            return await receive()
        await self.app(scope, replay, send)

class Login(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=500)

class SetupInput(Login):
    setup_code: str = Field(min_length=32, max_length=32)


class AdminChange(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    current_password: str = Field(max_length=500)
    new_password: str = Field(min_length=10, max_length=500)


class CurrentPassword(BaseModel):
    current_password: str = Field(max_length=500)


class CalendarDay(BaseModel):
    trade_date: date
    is_open: bool

def create_app(engine=None, origin=None, admin_hash=None, internal_token=None):
    engine = engine or make_engine()
    origin = (origin or os.environ.get("WEB_ORIGIN", "http://localhost:8080")).rstrip("/")
    admin_hash = admin_hash or os.environ.get("ADMIN_PASSWORD_HASH", "")
    internal_token = internal_token or os.environ.get("MCP_INTERNAL_TOKEN", "")
    username = os.environ.get("ADMIN_USERNAME", "admin")
    parsed = urlsplit(origin)
    if (parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.path
            or parsed.query or parsed.fragment or parsed.username):
        raise RuntimeError("WEB_ORIGIN must be an origin")
    if parsed.scheme == "http" and parsed.hostname not in ("localhost","127.0.0.1","testserver"):
        raise RuntimeError("non-loopback WEB_ORIGIN must use HTTPS")
    if internal_token and len(internal_token) < 32:
        raise RuntimeError("MCP_INTERNAL_TOKEN must contain at least 32 characters")
    settings = SettingsStore(engine)
    settings.bootstrap(username, admin_hash)
    limiter = LoginLimiter()
    setup_limiter = LoginLimiter()
    admin_limiter = LoginLimiter()
    secure = origin.startswith("https://")

    initialize_webdav(settings)
    backup_manager = BackupManager(engine, configured_state=runtime_state(settings.read("webdav")))
    backup_test_limiter = LoginLimiter()
    secret_limiter = LoginLimiter()
    initialize_monitor(settings)
    monitor = Monitor(engine, backup_manager, configured_state=monitor_state(settings.read("monitor")))
    mcp_access = MCPSettings(settings, origin, internal_token)
    gateway = MCPGateway(mcp_access, engine, origin)
    token_limiter = LoginLimiter()
    mcp_test_limiter = LoginLimiter()

    @asynccontextmanager
    async def lifespan(app):
        with engine.connect() as conn:
            conn.execute(select(reports.c.latest_version).limit(1))
        backup_manager.start()
        monitor.start()
        try:
            async with gateway.manager.run():
                yield
        finally:
            monitor.stop()
            backup_manager.stop()
            engine.dispose()
    app = FastAPI(title="FinanceDesk", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(LimitBody)

    @app.middleware("http")
    async def headers(request, call_next):
        res = await call_next(request)
        if request.url.path.startswith(("/api/", "/internal/", "/mcp")):
            res.headers["Cache-Control"] = "no-store"
        res.headers["X-Content-Type-Options"] = "nosniff"
        res.headers["X-Frame-Options"] = "DENY"
        res.headers["Referrer-Policy"] = "no-referrer"
        return res

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        # Log only authenticated internal validation failures; never store body or unknown user fields.
        if request.url.path=="/internal/v1/reports/publish" and mcp_access.legacy_authorized(
                request.headers.get("authorization","")):
            try:
                with engine.begin() as conn:
                    conn.execute(insert(logs).values(saved_at=datetime.now(SH).isoformat(),
                        trade_date="unknown",status="rejected",error_code="validation_failed",source="mcp"))
            except OperationalError:
                pass
        # Never echo input (reports can contain private holdings).
        return JSONResponse({"detail":"validation_failed",
             # Nested dictionary keys may themselves be private user data.
             "fields":[{"location": list(e["loc"][:1]), "type":e["type"]} for e in exc.errors()[:20]]}, 422)

    def browser_write(request: Request):
        if request.headers.get("origin") != origin or request.headers.get("x-financedesk") != "1":
            raise HTTPException(403, "csrf_rejected")

    def require_session(request: Request):
        token = request.cookies.get(COOKIE, "")
        if len(token) > 200 or not token or not settings.initialized():
            raise HTTPException(401, "login_required")
        with engine.connect() as conn:
            valid = conn.execute(select(sessions.c.expires_at).where(
                sessions.c.token_hash == token_hash(token))).scalar_one_or_none()
        if valid is None or valid <= int(time.time()):
            raise HTTPException(401, "login_required")
        return token

    def require_internal(request: Request):
        if not mcp_access.legacy_authorized(request.headers.get("authorization", "")):
            raise HTTPException(401, "unauthorized")

    @app.get("/healthz")
    def health():
        try:
            with engine.connect() as conn:
                conn.execute(select(reports.c.latest_version).limit(1))
        except Exception:
            return JSONResponse({"status":"unavailable"},503)
        return {"status":"ok"}

    @app.exception_handler(SettingsError)
    async def settings_error(request, exc):
        return JSONResponse({"detail": exc.code}, exc.status)

    @app.get("/api/v1/setup/status")
    def setup_status():
        return {"initialized": settings.initialized()}

    @app.post("/api/v1/setup", dependencies=[Depends(browser_write)])
    def setup(body: SetupInput):
        if not setup_limiter.allow():
            raise HTTPException(429, "too_many_attempts")
        settings.initialize(body.username, body.password, body.setup_code)
        return {"success": True}

    @app.post("/api/v1/login", dependencies=[Depends(browser_write)])
    def login(body: Login, response: Response):
        if not limiter.allow():
            raise HTTPException(429, "too_many_attempts")
        token, current_username = settings.login(body.username, body.password)
        response.set_cookie(COOKIE, token, httponly=True, secure=secure, samesite="strict",
                            max_age=86400, path="/")
        return {"username": current_username}

    @app.get("/api/v1/session")
    def session(_=Depends(require_session)):
        admin = settings.read("admin")
        if not admin:
            raise HTTPException(401, "login_required")
        return {"username": admin["username"]}

    @app.get("/api/v1/settings/account", dependencies=[Depends(require_session)])
    def account_settings():
        return {"username": settings.read("admin")["username"],
                "timezone": "Asia/Shanghai", "web_origin": origin}

    @app.post("/api/v1/settings/account", dependencies=[Depends(browser_write)])
    def change_account(body: AdminChange, response: Response, token=Depends(require_session)):
        if not admin_limiter.allow():
            raise HTTPException(429, "too_many_attempts")
        settings.change_admin(token, body.current_password, body.username, body.new_password)
        response.delete_cookie(COOKIE, path="/", secure=secure, httponly=True, samesite="strict")
        return {"success": True, "login_required": True}

    @app.post("/api/v1/logout", dependencies=[Depends(browser_write)])
    def logout(response: Response, token=Depends(require_session)):
        with engine.begin() as conn:
            conn.execute(delete(sessions).where(sessions.c.token_hash==token_hash(token)))
        response.delete_cookie(COOKIE, path="/", secure=secure, httponly=True, samesite="strict")
        return {"success":True}

    def persist(body, source):
        try:
            return publish(engine, body, origin, source=source)
        except OperationalError:
            return JSONResponse({"success":False,"status":"error","error_code":"database_unavailable",
                                 "retryable":True}, 503)

    @app.post("/internal/v1/reports/publish", dependencies=[Depends(require_internal)])
    def internal_publish(body: DailyReport):
        return persist(body,"mcp")

    @app.post("/api/v1/reports/import", dependencies=[Depends(require_session), Depends(browser_write)])
    def import_report(body: DailyReport):
        return persist(body,"manual")

    @app.get("/api/v1/reports", dependencies=[Depends(require_session)])
    def list_reports(limit: int=Query(100, ge=1, le=200), offset: int=Query(0, ge=0),
                     start_date: date | None=None, end_date: date | None=None):
        if start_date and end_date and start_date>end_date:
            raise HTTPException(422,"invalid_date_range")
        stmt=select(reports).where(reports.c.report_type=="daily_market")
        if start_date:
            stmt=stmt.where(reports.c.trade_date>=start_date.isoformat())
        if end_date:
            stmt=stmt.where(reports.c.trade_date<=end_date.isoformat())
        with engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt.order_by(
                reports.c.trade_date.desc()).limit(limit).offset(offset)).mappings()]

    @app.get("/api/v1/reports/{day}", dependencies=[Depends(require_session)])
    def report_detail(day: date, version: int | None=Query(None, ge=1)):
        with engine.connect() as conn:
            current=conn.execute(select(reports.c.latest_version).where(
                reports.c.trade_date==day.isoformat(),reports.c.report_type=="daily_market")).scalar_one_or_none()
            if current is None:
                raise HTTPException(404,"report_not_found")
            row=conn.execute(select(versions).where(
                versions.c.trade_date==day.isoformat(),versions.c.report_type=="daily_market",
                versions.c.version==(version or current))).mappings().one_or_none()
            if row is None:
                raise HTTPException(404,"version_not_found")
            history=conn.execute(select(versions.c.version, versions.c.saved_at).where(
                versions.c.trade_date==day.isoformat(),versions.c.report_type=="daily_market"
            ).order_by(versions.c.version.desc())).mappings().all()
            return {"version":row["version"],"latest_version":current,"saved_at":row["saved_at"],
                    "history":[dict(h) for h in history],"report":json.loads(row["payload"])}

    @app.get("/api/v1/stocks", dependencies=[Depends(require_session)])
    def stocks(q: str=Query(min_length=1,max_length=50),limit: int=Query(50,ge=1,le=100)):
        join=stock_refs.join(reports,and_(stock_refs.c.trade_date==reports.c.trade_date,
             stock_refs.c.report_type==reports.c.report_type,stock_refs.c.version==reports.c.latest_version))
        # One result per security, even if historical names differ.
        ranked=select(stock_refs.c.market,stock_refs.c.code,stock_refs.c.name,
            func.row_number().over(partition_by=(stock_refs.c.market,stock_refs.c.code),
                order_by=(case((stock_refs.c.name=="",1),else_=0),
                          stock_refs.c.trade_date.desc(),stock_refs.c.section,
                          stock_refs.c.row_index)).label("rank")
            ).select_from(join).where(stock_refs.c.code.contains(q,autoescape=True) |
                                     stock_refs.c.name.contains(q,autoescape=True)).subquery()
        with engine.connect() as conn:
            rows=conn.execute(select(ranked.c.market,ranked.c.code,ranked.c.name)
                .where(ranked.c.rank==1).order_by(case((ranked.c.code==q,0),else_=1),
                    ranked.c.market,ranked.c.code).limit(limit)).mappings()
            return [dict(r) for r in rows]

    @app.get("/api/v1/stocks/{market}/{code}", dependencies=[Depends(require_session)])
    def stock_detail(market: str,code: str,limit: int=Query(200,ge=1,le=500),offset: int=Query(0,ge=0)):
        if market not in ("SH","SZ","BJ") or len(code)!=6 or not code.isascii() or not code.isdigit():
            raise HTTPException(400,"invalid_symbol")
        join=stock_refs.join(reports,and_(stock_refs.c.trade_date==reports.c.trade_date,
             stock_refs.c.report_type==reports.c.report_type,stock_refs.c.version==reports.c.latest_version)
            )
        with engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            rows=conn.execute(select(stock_refs.c.trade_date,stock_refs.c.report_type,
                stock_refs.c.section,stock_refs.c.row_index,stock_refs.c.version)
                .select_from(join).where(stock_refs.c.market==market,stock_refs.c.code==code)
                .order_by(stock_refs.c.trade_date.desc(),stock_refs.c.section,stock_refs.c.row_index)
                .limit(limit).offset(offset)).mappings().all()
            keys=list(dict.fromkeys((r["trade_date"],r["report_type"],r["version"]) for r in rows))
            payloads={}
            # Fetch and deserialize each report exactly once, with bounded SQL parameters.
            for i in range(0,len(keys),100):
                for row in conn.execute(select(versions.c.trade_date,versions.c.report_type,
                        versions.c.version,versions.c.payload).where(tuple_(
                        versions.c.trade_date,versions.c.report_type,versions.c.version
                        ).in_(keys[i:i+100]))).mappings():
                    payloads[(row["trade_date"],row["report_type"],row["version"])]=json.loads(row["payload"])
            result=[]
            for r in rows:
                payload=payloads[(r["trade_date"],r["report_type"],r["version"])]
                result.append({"trade_date":r["trade_date"],"section":r["section"],"version":r["version"],
                    "quality":payload["data_quality"][r["section"]],
                    "data":payload[r["section"]][r["row_index"]]})
            return result

    @app.get("/api/v1/publish-logs", dependencies=[Depends(require_session)])
    def publish_logs(limit: int=Query(100,ge=1,le=200)):
        with engine.connect() as conn:
            return [dict(r) for r in conn.execute(select(logs).order_by(logs.c.id.desc()).limit(limit)).mappings()]

    @app.get("/api/v1/calendar", dependencies=[Depends(require_session)])
    def read_calendar(year: int | None=Query(None,ge=1990,le=2100)):
        year=year or datetime.now(SH).year
        with engine.connect() as conn:
            return [dict(r) for r in conn.execute(select(calendar).where(
                calendar.c.trade_date.startswith(str(year))).order_by(calendar.c.trade_date)).mappings()]

    @app.post("/api/v1/calendar", dependencies=[Depends(require_session),Depends(browser_write)])
    def write_calendar(days: list[CalendarDay]):
        if not days or len(days)>2000 or len({d.trade_date for d in days})!=len(days):
            raise HTTPException(422,"invalid_calendar")
        with engine.begin() as conn:
            for day in days:
                stmt=sqlite_insert(calendar).values(trade_date=day.trade_date.isoformat(),is_open=int(day.is_open))
                conn.execute(stmt.on_conflict_do_update(index_elements=[calendar.c.trade_date],
                             set_={"is_open":stmt.excluded.is_open}))
        return {"success":True,"count":len(days)}

    @app.get("/api/v1/settings/webdav", dependencies=[Depends(require_session)])
    def webdav_settings():
        return public_settings(settings)

    @app.post("/api/v1/settings/webdav", dependencies=[Depends(require_session),Depends(browser_write)])
    def update_webdav(body: WebdavInput):
        return save_settings(settings, backup_manager, body)

    @app.post("/api/v1/settings/webdav/test", dependencies=[Depends(require_session),Depends(browser_write)])
    def webdav_test():
        if not backup_test_limiter.allow():
            raise HTTPException(429, "too_many_attempts")
        return test_connection(settings)

    @app.post("/api/v1/settings/webdav/key", dependencies=[Depends(require_session),Depends(browser_write)])
    def webdav_key(body: CurrentPassword):
        if not secret_limiter.allow():
            raise HTTPException(429, "too_many_attempts")
        return export_key(settings, body.current_password)

    @app.get("/api/v1/backups", dependencies=[Depends(require_session)])
    def backup_status():
        return backup_manager.status()

    @app.post("/api/v1/backups/run", dependencies=[Depends(require_session),Depends(browser_write)])
    def run_backup():
        accepted, code = backup_manager.request()
        if not accepted:
            raise HTTPException(409, code)
        return {"success":True,"status":"queued"}

    @app.exception_handler(LedgerError)
    async def ledger_error(request, exc):
        return JSONResponse({"detail":exc.code},exc.status)

    @app.get("/api/v1/trades", dependencies=[Depends(require_session)])
    def trade_list(limit: int=Query(50,ge=1,le=200), offset: int=Query(0,ge=0),
                   market: str | None=None, code: str | None=None, include_voided: bool=True):
        symbol=None
        if market is not None or code is not None:
            if market not in ("SH","SZ","BJ") or not code or len(code)!=6 or not code.isascii() or not code.isdigit():
                raise HTTPException(422,"invalid_symbol")
            symbol=(market,code)
        return list_trades(engine,limit,offset,symbol,include_voided)

    @app.post("/api/v1/trades", dependencies=[Depends(require_session),Depends(browser_write)])
    def trade_create(body: TradeInput):
        return add_trade(engine,body)

    @app.post("/api/v1/trades/{trade_id}/void", dependencies=[Depends(require_session),Depends(browser_write)])
    def trade_void(trade_id: int, body: VoidInput):
        return void_trade(engine,trade_id,body.reason)

    @app.get("/api/v1/portfolio/ledger", dependencies=[Depends(require_session)])
    def ledger_view(as_of: date | None=None, report_version: int | None=Query(None,ge=1)):
        day=as_of or datetime.now(SH).date()
        if day>datetime.now(SH).date():
            raise HTTPException(422,"future_date")
        return portfolio(engine,day.isoformat(),report_version)

    @app.get("/api/v1/portfolio/history", dependencies=[Depends(require_session)])
    def portfolio_history(limit: int=Query(200,ge=1,le=1000), through: date | None=None):
        return snapshot_history(engine,limit,through.isoformat() if through else None)

    @app.get("/api/v1/observations/verify", dependencies=[Depends(require_session)])
    def observation_verification(start_date: date, end_date: date, kind: str="watch",
                                 as_of: date | None=None, limit: int=Query(30,ge=1,le=100),
                                 offset: int=Query(0,ge=0,le=50000),
                                 market: str | None=None, code: str | None=None):
        symbol=None
        if market is not None or code is not None:
            if market not in ("SH","SZ","BJ") or not code or len(code)!=6 or not code.isascii() or not code.isdigit():
                raise HTTPException(422,"invalid_symbol")
            symbol=(market,code)
        return verify_observations(engine,start_date,end_date,as_of or datetime.now(SH).date(),
                                   kind,limit,offset,symbol)

    @app.get("/api/v1/period-reports", dependencies=[Depends(require_session)])
    def period_reports(kind: str="week", anchor: date | None=None):
        return build_period_report(engine,kind,anchor or datetime.now(SH).date())

    @app.get("/api/v1/backtests/datasets", dependencies=[Depends(require_session)])
    def backtest_datasets(limit: int=Query(50,ge=1,le=100), offset: int=Query(0,ge=0)):
        return dataset_list(engine,limit,offset)

    @app.post("/api/v1/backtests/datasets", dependencies=[Depends(require_session),Depends(browser_write)])
    def backtest_import(body: DatasetInput):
        return import_dataset(engine,body)

    @app.post("/api/v1/backtests/datasets/csv", dependencies=[Depends(require_session),Depends(browser_write)])
    def backtest_import_csv(body: CSVInput):
        return import_dataset(engine,parse_csv(body))

    @app.get("/api/v1/backtests/runs", dependencies=[Depends(require_session)])
    def backtest_history(limit: int=Query(30,ge=1,le=100), offset: int=Query(0,ge=0)):
        return run_list(engine,limit,offset)

    @app.post("/api/v1/backtests/runs", dependencies=[Depends(require_session),Depends(browser_write)])
    def backtest_create(body: RunInput):
        return run_backtest(engine,body)

    @app.get("/api/v1/backtests/runs/{identity}", dependencies=[Depends(require_session)])
    def backtest_detail(identity: str):
        if len(identity)!=64 or any(c not in "0123456789abcdef" for c in identity):
            raise HTTPException(422,"invalid_backtest_id")
        return run_detail(engine,identity)

    @app.get("/api/v1/settings/mcp", dependencies=[Depends(require_session)])
    def mcp_settings():
        return mcp_access.public()

    @app.post("/api/v1/settings/mcp", dependencies=[Depends(require_session),Depends(browser_write)])
    def update_mcp_settings(body: MCPInput):
        return mcp_access.save(body)

    @app.get("/api/v1/settings/mcp/tokens", dependencies=[Depends(require_session)])
    def mcp_token_list():
        return mcp_access.list_tokens()

    @app.post("/api/v1/settings/mcp/tokens", dependencies=[Depends(require_session),Depends(browser_write)])
    def create_mcp_token(body: TokenInput):
        if not token_limiter.allow():
            raise HTTPException(429,"too_many_attempts")
        return mcp_access.create(body)

    @app.post("/api/v1/settings/mcp/tokens/{identity}/revoke", dependencies=[Depends(require_session),Depends(browser_write)])
    def revoke_mcp_token(identity: str):
        return mcp_access.revoke(identity)

    @app.post("/api/v1/settings/mcp/test", dependencies=[Depends(require_session),Depends(browser_write)])
    def test_mcp_token(body: TokenCheck):
        if not mcp_test_limiter.allow():
            raise HTTPException(429,"too_many_attempts")
        return mcp_access.test_token(body.token)

    @app.get("/api/v1/settings/monitor", dependencies=[Depends(require_session)])
    def monitor_settings():
        return public_monitor_settings(settings)

    @app.post("/api/v1/settings/monitor", dependencies=[Depends(require_session),Depends(browser_write)])
    def update_monitor_settings(body: MonitorInput):
        return save_monitor_settings(settings, monitor, body)

    @app.get("/api/v1/monitor", dependencies=[Depends(require_session)])
    def monitor_status():
        return monitor.status()

    @app.post("/api/v1/monitor/test/{channel}", dependencies=[Depends(require_session),Depends(browser_write)])
    def monitor_test(channel: str):
        return monitor.request_test(channel)

    # Register the exact ASGI path before the frontend catch-all, without a redirect.
    app.router.routes.append(Route("/mcp", gateway))
    dist=Path(os.environ.get("FINANCEDESK_STATIC","frontend/dist")).resolve()
    if (dist/"index.html").is_file():
        if (dist/"assets").is_dir():
            app.mount("/assets",StaticFiles(directory=dist/"assets"),name="assets")
        @app.get("/{path:path}")
        def frontend(path:str):
            if path.split("/")[0] in ("api","internal","healthz","mcp"):
                raise HTTPException(404)
            return FileResponse(dist/"index.html", headers={"Cache-Control":"no-cache"})
    return app
