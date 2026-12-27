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


def receipt_kind(reply):
    """Keep only an outcome class from the server. Never store dates, URLs, or report bodies."""
    if reply.get("success") is not True:
        return "failed" if reply.get("success") is False else "unknown"
    if reply.get("dry_run") is True and reply.get("status") == "preview":
        return "preview"
    if (reply.get("dry_run") is not False or type(reply.get("version")) is not int
            or reply["version"] < 1 or type(reply.get("is_test")) is not bool
            or not isinstance(reply.get("trade_date"), str)
            or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", reply["trade_date"])
            or reply.get("report_type") not in ("post_market", "intraday", "pre_market")
            or reply.get("status") not in ("created" if reply["version"] == 1 else "updated", "duplicate")):
        return "unknown"
    return "test" if reply["is_test"] else reply["status"]


def _protocol_state(previous, item):
    """Keep one unresolved warning per credential across unrelated reads and restarts."""
    if item["tool"] != PUBLISH or item.get("preview"):
        return previous
    if item.get("missing"):
        return dict(first=previous["first"] if previous else item["time"],
                    time=item["time"], count=(previous["count"] if previous else 0) + 1,
                    missing=item["missing"], server=item.get("server"))
    if (item.get("ok") and item.get("receipt") in ("created", "updated") and item.get("strict")
            and item.get("thresholds") and item.get("missing") == []):
        return None
    return previous


def _prior_warning(conn, actor, entry):
    if "protocol_warning" in entry:
        return entry["protocol_warning"]
    # v1.1.17 stored only the shared, bounded submission log.
    warning = None
    for row in reversed(admin_history.recent(conn, "protocol")):
        if row["actor"] == actor:
            warning = _protocol_state(warning, row["event"])
    return warning


def bridge_profile(request, strict, targets, reply):
    # Older independent bridges did not report omitted parameters.
    allowed = (*FLAGS, "report.is_test", "report.report_type")
    raw = request.headers.get("x-mcp-missing")
    result = {"strict": strict, "preview": False, "receipt": receipt_kind(reply)}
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
                    key = "tool." + actor
                    old = admin_history.recent(conn, key)
                    warning = _prior_warning(conn, actor, old[0] if old else {})
                    admin_history.append(conn, key, {"call": item,
                        "protocol_warning": _protocol_state(warning, item)}, limit=1)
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
            publication = None
            if name == PUBLISH:
                kind = receipt_kind(detail)
                preview = args.get("dry_run") is True
                ok = ok and (kind == "preview" if preview else kind in ("test", "created", "updated", "duplicate"))
                publication = {**profile(args), "receipt": kind}
            self.observe(engine, identity, name, ok, publication=publication,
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
                    entry = json.loads(value)[0]
                    call = entry["call"]
                    if isinstance(call, dict) and call.get("tool") in REQUIRES:
                        rows[actor] = {"call": call}
                        if "protocol_warning" in entry:
                            rows[actor]["protocol_warning"] = entry["protocol_warning"]
                        if call["tool"] == PUBLISH:
                            rows[actor]["publication"] = call
                except (ValueError, IndexError, TypeError, KeyError):
                    continue
        legacy = {}
        for entry in admin_history.recent(conn, "protocol"):
            actor, event = entry["actor"], entry["event"]
            if actors is None or actor in actors:
                usage = rows.setdefault(actor, {})
                usage.setdefault("publication", event)
                if "protocol_warning" not in usage:
                    legacy.setdefault(actor, []).append(event)
        for actor, events in legacy.items():
            warning = None
            for event in reversed(events):
                warning = _protocol_state(warning, event)
            rows[actor]["protocol_warning"] = warning
        with self._lock:
            for actor, details in self._recent.items():
                if actors is None or actor in actors:
                    for key, item in details.items():
                        current = rows.setdefault(actor, {})
                        if current.get(key, {}).get("time", 0) <= item["time"]:
                            current[key] = item
        return rows
