"""Per-connection protocol warnings depend on real, successful MCP receipts."""
import json

from backend import admin_history, oauth
from backend.mcp_usage import ToolUsage, PUBLISH
from test_archive import engine
from test_mcp_portfolio import rpc, bearer
from test_oauth import configure, grant, web
from test_row_targets import example


def test_warning_survives_other_tools_preview_and_restart_until_strict_archive(engine, web):
    access = web.post("/oauth/token", auth=(oauth.CLIENT, configure(web)), data=grant(web)).json()["access_token"]
    other = bearer(engine, "reports.write")

    def snapshot():
        with engine.connect() as conn:
            return ToolUsage().snapshot(conn)

    args = example()
    assert rpc(web, access, PUBLISH, report=args["report"])["success"]
    actor, = snapshot().keys()
    warning = snapshot()[actor]["protocol_warning"]
    assert actor.startswith("oauth:") and warning["count"] == 1 and "dry_run" in warning["missing"]
    assert rpc(web, access, PUBLISH, **args)["success"]
    args["dry_run"] = False
    assert rpc(web, access, PUBLISH, **args)["status"] == "duplicate"
    assert rpc(web, other, PUBLISH, report=args["report"])["success"]
    assert rpc(web, access)
    assert snapshot()[actor]["protocol_warning"] == warning
    # Preserve warnings across unrelated requests, including when the global log rotates.
    with engine.begin() as conn:
        admin_history.append(conn, "protocol", dict(actor="bearer:99", event={"tool": PUBLISH}), limit=1)
    assert not rpc(web, access, "get_portfolio")["success"]
    assert snapshot()[actor]["protocol_warning"] == warning
    args["report"]["is_test"] = False
    assert rpc(web, access, PUBLISH, **args)["status"] == "created"
    records = snapshot()
    assert records[actor]["protocol_warning"] is None
    assert records[actor]["publication"]["receipt"] == "created"
    assert any(r.get("protocol_warning") for a, r in records.items() if a.startswith("bearer:"))
    for private in [access, other, args["report"]["trade_date"], "demo_fixture", "SZ000823"]:
        assert private not in json.dumps(records)


def test_old_history_and_unknown_receipts_do_not_claim_recovery(engine):
    actor = "bearer:15"
    with engine.begin() as conn:
        admin_history.append(conn, "protocol", dict(actor=actor, event=dict(tool=PUBLISH, time=1, missing=["dry_run"])))
        assert ToolUsage().snapshot(conn, {actor})[actor]["protocol_warning"]["count"] == 1
        assert not ToolUsage().snapshot(conn, {"bearer:16"})
    usage = ToolUsage()
    request = dict(method="tools/call", params=dict(name=PUBLISH, arguments={**example(), "dry_run": False}))
    incomplete = dict(success=True, status="created", report_type="post_market", dry_run=False, is_test=False, version=1)
    for receipt in [{"success": True}, incomplete, {**incomplete, "trade_date": "2026-01-05", "version": 2}]:
        usage.observe_http(engine, dict(actor=actor, scopes=["reports.write"]), json.dumps(request),
                           json.dumps({"result": {"structuredContent": receipt}}))
        with engine.connect() as conn:
            state = ToolUsage().snapshot(conn)[actor]
            assert state["protocol_warning"]["missing"] == ["dry_run"]
            assert state["publication"]["receipt"] == "unknown" and not state["publication"]["ok"]
