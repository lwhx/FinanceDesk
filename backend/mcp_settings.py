"""Independent hashed bearer credentials for the write-only MCP endpoint."""
import os
import re
import secrets
import time
from urllib.parse import urlsplit

from pydantic import BaseModel, Field
from sqlalchemy import select, insert, update, func, or_

from .db import mcp_tokens as tokens
from .security import token_hash
from .settings import SettingsError

BEARER_KINDS=("bearer","legacy_bearer")
LOCAL_HOSTS=("localhost","127.0.0.1","::1","testserver")


class MCPInput(BaseModel):
    revision: int = Field(ge=1)
    enabled: bool
    public_url: str = Field(max_length=2048)
    legacy_bridge_enabled: bool = False


class TokenInput(BaseModel):
    name: str = Field(min_length=1,max_length=100)
    expires_in_days: int | None = Field(default=90,ge=1,le=3650)
    current_password: str = Field(max_length=500)


class TokenCheck(BaseModel):
    token: str = Field(min_length=32,max_length=500)


def checked_url(value):
    try:
        u=urlsplit(value.strip())
        if (u.scheme not in ("http","https") or not u.hostname or u.path!="/mcp"
                or u.username is not None or u.password is not None or u.query or u.fragment
                or (u.scheme=="http" and u.hostname not in LOCAL_HOSTS)
                or not re.fullmatch(r"[A-Za-z0-9.\-\[\]:]+",u.netloc)):
            raise ValueError()
        _=u.port
        return u.geturl()
    except ValueError:
        raise SettingsError("invalid_mcp_url",422) from None


def allowed_hosts(public_url,origin):
    hosts={"localhost","localhost:*","127.0.0.1","127.0.0.1:*","[::1]","[::1]:*"}
    for url in (public_url,origin):
        u=urlsplit(url)
        hosts.add(u.netloc.lower())
        if u.port is None:
            hosts.add(u.netloc.lower()+(":443" if u.scheme=="https" else ":80"))
    return sorted(hosts)


def valid_legacy_secret(value):
    return isinstance(value,str) and 32<=len(value)<=500 and value.isascii()


def active(row,now):
    return bool(row and row["revoked_at"] is None and
                (row["expires_at"] is None or row["expires_at"]>now))


class MCPSettings:
    def __init__(self,store,origin,internal_token=""):
        self.store,self.engine,self.origin=store,store.engine,origin
        self.internal_token=internal_token
        self.bootstrap()

    def bootstrap(self):
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            if self.store.read("mcp",conn) is not None:
                return
            bearer=os.environ.get("MCP_BEARER_TOKEN","")
            legacy=valid_legacy_secret(self.internal_token)
            imported=valid_legacy_secret(bearer) and not secrets.compare_digest(bearer.encode(),self.internal_token.encode())
            self.store.write(conn,"mcp",{"enabled":bool(legacy or imported),
                                           "public_url":self.origin+"/mcp"})
            now=int(time.time())
            if legacy:
                conn.execute(insert(tokens).values(id="legacy_bridge",name="Legacy internal bridge",
                    kind="legacy_bridge",token_hash=token_hash(self.internal_token),created_at=now))
            if imported:
                conn.execute(insert(tokens).values(id="legacy_bearer",name="Migrated MCP token",
                    kind="legacy_bearer",token_hash=token_hash(bearer),created_at=now))

    def bridge_enabled(self,conn,now=None):
        if not valid_legacy_secret(self.internal_token):
            return False
        row=conn.execute(select(tokens).where(tokens.c.id=="legacy_bridge")).mappings().one_or_none()
        return active(row,now or int(time.time())) and secrets.compare_digest(
            row["token_hash"],token_hash(self.internal_token))

    def legacy_authorized(self,header):
        if not self.internal_token or not secrets.compare_digest(
                header.encode(),("Bearer "+self.internal_token).encode()):
            return False
        with self.engine.connect() as conn:
            return bool(self.store.read("admin",conn) and self.store.read("mcp",conn)["enabled"]
                        and self.bridge_enabled(conn))

    def public(self):
        with self.engine.connect() as conn:
            cfg,revision=self.store.versioned("mcp",conn)
            bridge=self.bridge_enabled(conn)
        return {"revision":revision,"enabled":cfg["enabled"],"public_url":cfg["public_url"],
                "legacy_bridge_enabled":bridge,"allowed_hosts":allowed_hosts(cfg["public_url"],self.origin),
                "transport":"streamable_http","authentication":"static_bearer",
                "oauth_supported":False}

    def save(self,body):
        url=checked_url(body.public_url)
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            _,revision=self.store.versioned("mcp",conn)
            if revision!=body.revision:
                raise SettingsError("settings_conflict")
            bridge=self.bridge_enabled(conn)
            if body.legacy_bridge_enabled and not bridge:
                raise SettingsError("legacy_bridge_cannot_enable")
            if not body.legacy_bridge_enabled and bridge:
                conn.execute(update(tokens).where(tokens.c.id=="legacy_bridge").values(revoked_at=int(time.time())))
            self.store.write(conn,"mcp",{"enabled":body.enabled,"public_url":url})
        return self.public()

    def list_tokens(self):
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(select(
                tokens.c.id,tokens.c.name,tokens.c.kind,tokens.c.created_at,tokens.c.expires_at,
                tokens.c.revoked_at,tokens.c.last_used_at).where(tokens.c.kind.in_(BEARER_KINDS))
                .order_by((tokens.c.revoked_at.is_(None)).desc(),tokens.c.created_at.desc())
                .limit(200)).mappings()]

    def create(self,body):
        name=body.name.strip()
        if not name or any(ord(c)<32 for c in name):
            raise SettingsError("invalid_token_name",422)
        self.store.verify_admin_password(body.current_password)
        token="fdmcp_"+secrets.token_urlsafe(32)
        identity=secrets.token_hex(16)
        now=int(time.time())
        expires=now+body.expires_in_days*86400 if body.expires_in_days else None
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            count=conn.execute(select(func.count()).select_from(tokens).where(
                tokens.c.kind.in_(BEARER_KINDS),tokens.c.revoked_at.is_(None),
                or_(tokens.c.expires_at.is_(None),tokens.c.expires_at>now))).scalar_one()
            if count>=50:
                raise SettingsError("mcp_token_limit")
            conn.execute(insert(tokens).values(id=identity,name=name,kind="bearer",
                token_hash=token_hash(token),created_at=now,expires_at=expires))
        return {"id":identity,"name":name,"token":token,"created_at":now,"expires_at":expires}

    def revoke(self,identity):
        if identity!="legacy_bearer" and not re.fullmatch(r"[a-f0-9]{32}",identity):
            raise SettingsError("mcp_token_not_found",404)
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            row=conn.execute(select(tokens).where(tokens.c.id==identity,
                tokens.c.kind.in_(BEARER_KINDS))).mappings().one_or_none()
            if not row:
                raise SettingsError("mcp_token_not_found",404)
            if row["revoked_at"] is None:
                ids=[identity]
                if row["kind"]=="legacy_bearer":
                    ids.append("legacy_bridge")
                conn.execute(update(tokens).where(tokens.c.id.in_(ids),tokens.c.revoked_at.is_(None))
                    .values(revoked_at=int(time.time())))
        return {"success":True}

    def authorize(self,token,touch=True):
        if not valid_legacy_secret(token):
            return None
        now=int(time.time())
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            cfg=self.store.read("mcp",conn)
            if not cfg["enabled"] or not self.store.read("admin",conn):
                return None
            row=conn.execute(select(tokens).where(tokens.c.token_hash==token_hash(token),
                tokens.c.kind.in_(BEARER_KINDS))).mappings().one_or_none()
            if not active(row,now):
                return None
            if touch and (row["last_used_at"] is None or now-row["last_used_at"]>=60):
                conn.execute(update(tokens).where(tokens.c.id==row["id"]).values(last_used_at=now))
            return {"allowed_hosts":allowed_hosts(cfg["public_url"],self.origin),
                    "public_url":cfg["public_url"]}

    def test_token(self,token):
        result=self.authorize(token,touch=False)
        if not result:
            raise SettingsError("mcp_token_invalid_or_disabled",403)
        return {"success":True,"verified":"local_token","public_url":result["public_url"]}
