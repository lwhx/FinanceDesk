"""Bounded administrative observations. Never retain arguments, payloads or credentials."""
import json
import re
import time
from collections import OrderedDict
from threading import Lock

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from . import admin_history, __version__
from .db import app_settings
from .mcp_permissions import REQUIRES, SCOPES, permitted
from .quality_targets import Targets, guarded_targets

PUBLISH = "publish_daily_report"
ACTOR = re.compile(r"(?:bearer:[1-9][0-9]{0,18}|oauth:[0-9a-f]{16})")
FLAGS = ("dry_run", "require_clean", *Targets.model_fields)


def bridge_profile(request, strict, targets):
    # Older independent bridges did not report omitted parameters.
    allowed = (*FLAGS, "report.is_test", "report.report_type")
    raw = request.headers.get("x-mcp-missing")
    result = {"strict": strict, "preview": False}
    if raw is not None:
        result["missing"] = [k for k in allowed if k in raw.split(",")]
    if targets is not None:
        result["thresholds"] = guarded_targets(request.headers.get("x-mcp-session"), targets.model_dump())
    return result


def profile(arguments):
    """Missing keys describe this one call, not the client's entire tool cache."""
    report = arguments.get("report")
    report = report if isinstance(report, dict) else {}
    missing = [key for key in FLAGS if key not in arguments]
    if type(report.get("is_test")) is not bool:
        missing.append("report.is_test")
    if report.get("report_type") not in ("pre_market", "intraday", "post_market"):
        missing.append("report.report_type")
    return {"thresholds": guarded_targets(report.get("report_type"), arguments),
            "missing": missing, "strict": arguments.get("require_clean") is True,
            "preview": arguments.get("dry_run") is True}


class ToolUsage:
    def __init__(self):
        self._recent = OrderedDict()
        self._lock = Lock()

    def observe(self, engine, identity, name, success, *, publication=None, preview=False, listing=None):
        actor = identity.get("actor", "")
        if not ACTOR.fullmatch(actor) or (name != "tools/list" and name not in REQUIRES):
            return
        scopes = [s for s in SCOPES if s in identity.get("scopes", ())]
        key = "discovery" if name == "tools/list" else "call"
        item = dict(time=int(time.time()), tool=name, ok=bool(success), scopes=scopes,
                    count=sum(permitted(n, scopes) for n in REQUIRES), preview=preview)
        if listing is not None:
            # Count only recognized tools actually returned to this connection.
            visible = {t["name"] for t in listing if isinstance(t, dict) and isinstance(t.get("name"), str)
                       and t["name"] in REQUIRES and permitted(t["name"], scopes)}
            item["expected"] = item["count"]
            item["count"] = len(visible)
            item["unexpected"] = len(listing) - len(visible)
            item["missing_tools"] = [n for n in REQUIRES if permitted(n, scopes) and n not in visible]
        if publication is not None:
            item.update(publication)
            item["server"] = __version__
        with self._lock:
            record = self._recent.pop(actor, {})
            if key == "discovery":
                # A new listing starts a fresh joint check, even within the same second.
                record.pop("preflight", None)
            record[key] = item
            if name == PUBLISH:
                record["publication"] = item
                if item["preview"]:
                    record["preflight"] = item
            self._recent[actor] = record
            if len(self._recent) > 256:
                self._recent.popitem(last=False)
        # Do not turn a dry run or a catalog lookup into a durable write.
        if key == "call" and not item["preview"]:
            try:
                with engine.begin() as conn:
                    conn.exec_driver_sql("BEGIN IMMEDIATE")
                    admin_history.append(conn, "tool." + actor, {"call": item}, limit=1)
                    if name == PUBLISH:
                        admin_history.append(conn, "protocol", {"actor": actor, "event": item}, limit=50)
            except (SQLAlchemyError, ValueError, TypeError, KeyError, IndexError):
                pass  # Telemetry must not alter a completed tool response.

    def observe_http(self, engine, identity, request, response):
        try:
            req = json.loads(request)
            if req.get("method") == "initialize":
                params = req.get("params", {})
                result = json.loads(response).get("result") or {}
                actor = identity.get("actor", "")
                if not ACTOR.fullmatch(actor) or not result:
                    return
                # Keep only bounded version numbers, never a user-defined client name or raw input.
                version = params.get("clientInfo", {}).get("version")
                proto = result.get("protocolVersion")
                event = {"time": int(time.time()), "server": __version__,
                         "version": version if isinstance(version, str) and re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){1,3}", version) else None,
                         "protocol": proto if isinstance(proto, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", proto) else None}
                with self._lock:
                    self._recent.setdefault(actor, {})["handshake"] = event
                    self._recent.move_to_end(actor)
                    if len(self._recent) > 256:
                        self._recent.popitem(last=False)
                return
            if req.get("method") not in ("tools/list", "tools/call"):
                return
            reply = json.loads(response)
            result = reply.get("result") or {}
            if req["method"] == "tools/list":
                if isinstance(result.get("tools"), list):
                    self.observe(engine, identity, "tools/list", True, listing=result["tools"])
                return
            params = req["params"]
            name, args = params["name"], params.get("arguments") or {}
            if not isinstance(name, str) or name not in REQUIRES:
                return
            detail = result.get("structuredContent") or {}
            # FastMCP may serialize a dict as one JSON text block.
            if name == PUBLISH and not detail:
                content = result.get("content")
                if isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict):
                    try:
                        parsed = json.loads(content[0].get("text", ""))
                        if isinstance(parsed, dict):
                            detail = parsed
                    except (ValueError, TypeError):
                        pass
            ok = bool(result) and not (reply.get("error") or result.get("isError")) and detail.get("success", True)
            if name == PUBLISH and args.get("dry_run") is True:
                ok = (ok and detail.get("success") is True and detail.get("status") == "preview"
                      and detail.get("dry_run") is True)
            self.observe(engine, identity, name, ok, publication=profile(args) if name == PUBLISH else None,
                         preview=args.get("dry_run", name.startswith("sync_")) is True)
        except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
            return

    def snapshot(self, conn, actors=None):
        query = select(app_settings.c.key, app_settings.c.value).where(
            app_settings.c.key.like("history.tool.%")).order_by(app_settings.c.updated_at.desc()).limit(256)
        rows = {}
        for key, value in conn.execute(query):
            actor = key.removeprefix("history.tool.")
            if ACTOR.fullmatch(actor) and (actors is None or actor in actors):
                try:
                    call = json.loads(value)[0]["call"]
                    if isinstance(call, dict) and call.get("tool") in REQUIRES:
                        rows[actor] = {"call": call}
                        if call["tool"] == PUBLISH:
                            rows[actor]["publication"] = call
                except (ValueError, IndexError, TypeError, KeyError):
                    continue
        for entry in admin_history.recent(conn, "protocol"):
            actor, event = entry["actor"], entry["event"]
            if actors is None or actor in actors:
                rows.setdefault(actor, {}).setdefault("publication", event)
        with self._lock:
            for actor, details in self._recent.items():
                if actors is None or actor in actors:
                    for key, item in details.items():
                        current = rows.setdefault(actor, {})
                        if current.get(key, {}).get("time", 0) <= item["time"]:
                            current[key] = item
        return rows
