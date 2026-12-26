"""Evidence for automatic publication is local, scoped and read-only."""
import json
from datetime import timedelta

from sqlalchemy import insert, update

from backend.archive import publish
from backend.db import calendar, legacy_tests, scheduled_reports, versions
from backend.publication_center import publications
from backend.publication_plans import PlansUpdate, update_plans
from backend.settings import SettingsSnapshot
from test_archive import DAY, ORIGIN, engine, report
from test_publication_center import NOW


def test_diagnostics_keep_mcp_arrivals_separate_from_archive_quality(engine, monkeypatch):
    from backend import publication_center

    publish(engine, report(report_type="pre_market"), ORIGIN, source="mcp", dry_run=True)
    publish(engine, report(report_type="pre_market", is_test=True), ORIGIN, source="mcp")
    publish(engine, report(report_type="intraday", base_version=2), ORIGIN, source="mcp")
    publish(engine, report(), ORIGIN, source="mcp", token_name="PRIVATE")
    publish(engine, report(base_version=1, market_summary={"conclusion": "PRIVATE"},
                           generated_at=DAY+"T22:00:00+08:00"), ORIGIN, source="manual")
    publish(engine, report(), ORIGIN, source="mcp")
    with engine.begin() as conn:
        conn.execute(update(versions).where(versions.c.version == 2).values(saved_at=NOW.isoformat()))

    checked = []
    assess = publication_center.assess

    def observed(payload, conn, **kwargs):
        checked.append(kwargs["saved_at"])
        return assess(payload, conn, **kwargs)

    monkeypatch.setattr(publication_center, "assess", observed)
    ordinary = publications(engine, SettingsSnapshot(), days=1, now=NOW)
    assert ordinary["diagnostics"] is None and not checked
    view = publications(engine, SettingsSnapshot(), days=1, now=NOW, diagnostics=True)
    assert "PRIVATE" not in json.dumps(view)
    assert checked == [NOW.isoformat()]  # Only the newest formal version per session.
    pre, intra, post = view["rows"]
    assert [r["gap_kind"] for r in (pre, intra, post)] == ["unconfirmed", "missing", None]
    assert view["latest_mcp_submission"]["status"] == "duplicate"
    history = view["diagnostics"]
    for s in ("pre_market", "intraday"):
        assert history[s]["mcp"] is None and history[s]["latest"] is None
    assert history["post_market"]["mcp"]["version"] == 1
    latest = history["post_market"]["latest"]
    assert latest["version"] == 2 and not latest["quality"]["met"]
    assert latest["quality"]["rows"]["closes"]["minimum"] == 1


def test_default_plan_uses_dated_evidence_and_explicit_scope_overrides_it(engine):
    days = [(NOW.date() + timedelta(days=n)).isoformat() for n in (-1, 1)]
    with engine.begin() as conn:
        conn.execute(insert(calendar), [dict(trade_date=d, is_open=1) for d in days])
        stamp = int(NOW.timestamp())
        conn.execute(insert(scheduled_reports), [
            dict(trade_date=days[1], report_type=session, status=status, run_at=stamp,
                 next_attempt=stamp, created_at=stamp, payload="PRIVATE")
            for session, status in [("intraday", "pending"), ("post_market", "cancelled")]])
    publish(engine, report(report_type="pre_market"), ORIGIN, source="mcp")
    now = NOW+timedelta(days=1)
    view = publications(engine, SettingsSnapshot(), days=3, now=now, diagnostics=True)
    assert "PRIVATE" not in json.dumps(view)
    assert [r["gap_kind"] for r in view["rows"]] == [
        "missing", "missing", "unconfirmed",
        None, "unconfirmed", "unconfirmed",
        "unconfirmed", "unconfirmed", "unconfirmed",
    ]
    diag = view["diagnostics"]
    assert diag["pre_market"]["latest"]["quality"]["met"]
    assert diag["intraday"]["appointment_at"] == stamp
    assert diag["post_market"]["appointment_at"] is None
    update_plans(engine, PlansUpdate(revision="initial", plans={
        "pre_market": dict(enabled=False, start_date=DAY),
        "intraday": dict(enabled=True, start_date=days[1]),
        "post_market": dict(enabled=True, start_date=None),
    }))
    view = publications(engine, SettingsSnapshot(), days=3, now=now)
    assert [r["gap_kind"] for r in view["rows"]] == [
        "outside", "missing", "missing",
        None, "historical", "missing",
        "outside", "historical", "missing",
    ]
    assert [r["gap_kind"] for r in publications(engine, SettingsSnapshot(), days=1,
                                                now=now.replace(hour=7))["rows"]] == [None]*3


def test_legacy_test_and_unreadable_archives_do_not_report_successful_quality(engine):
    publish(engine, report(), ORIGIN, source="mcp")
    publish(engine, report(report_type="intraday"), ORIGIN, source="manual")
    with engine.begin() as conn:
        conn.execute(insert(legacy_tests).values(trade_date=DAY, version=1))
        conn.execute(update(versions).where(versions.c.report_type == "intraday").values(payload="PRIVATE"))
    view = publications(engine, SettingsSnapshot(), days=1, now=NOW, diagnostics=True)
    assert "PRIVATE" not in json.dumps(view)
    assert view["rows"][2]["migration_pending"]
    assert view["latest_mcp_archive_at"] is None
    assert view["diagnostics"]["post_market"]["latest"] is None
    assert view["diagnostics"]["post_market"]["mcp"] is None
    assert view["diagnostics"]["intraday"]["latest"]["quality"] is None


def test_failed_or_running_appointments_and_real_attempts_are_slot_specific(engine):
    timestamp = int(NOW.timestamp())
    with engine.begin() as conn:
        conn.execute(insert(scheduled_reports), [
            dict(trade_date=DAY, report_type=session, status=status, created_at=timestamp,
                 run_at=timestamp, next_attempt=timestamp+300)
            for session, status in [("pre_market", "running"), ("intraday", "failed")]
        ])
    for source in ("mcp", "manual"):
        publish(engine, report(base_version=2), ORIGIN, source=source)
    view = publications(engine, SettingsSnapshot(), days=1, now=NOW, diagnostics=True)
    assert [r["gap_kind"] for r in view["rows"]] == ["missing"]*3
    assert view["rows"][1]["schedule_failed"] and not view["rows"][1]["schedule"]
    assert view["rows"][2]["submission"]["source"] == "manual"
    assert view["diagnostics"]["pre_market"]["running"]
    assert view["diagnostics"]["pre_market"]["appointment_at"] is None
    assert view["diagnostics"]["post_market"]["mcp"] is None


def test_late_mcp_backfill_does_not_change_assumed_start_or_latest_trade_date(engine):
    prior = (NOW.date()-timedelta(days=2)).isoformat()
    middle = (NOW.date()-timedelta(days=1)).isoformat()
    with engine.begin() as conn:
        conn.execute(insert(calendar), [dict(trade_date=day, is_open=1) for day in (prior, middle)])
    publish(engine, report(), ORIGIN, source="mcp")
    earlier = report().model_dump(mode="json")
    earlier["trade_date"] = earlier["data_sources"][0]["data_date"] = prior
    earlier["generated_at"] = prior + "T20:30:00+08:00"
    earlier["data_sources"][0]["acquired_at"] = prior + "T20:00:00+08:00"
    assert publish(engine, report(**earlier), ORIGIN, source="mcp")["success"]
    view = publications(engine, SettingsSnapshot(), NOW.date()-timedelta(days=1), 1, now=NOW, diagnostics=True)
    assert view["rows"][2]["gap_kind"] == "unconfirmed"
    data = view["diagnostics"]["post_market"]
    assert data["mcp"]["first_day"] == data["latest"]["trade_date"] == DAY
    assert data["mcp"]["trade_date"] == prior


def test_latest_gives_bounded_actionable_diagnostics_without_report_values(engine):
    from test_row_targets import example

    draft = example()["report"]
    draft["is_test"] = False
    index = draft["market_indices"][0]
    draft["market_indices"] = [
        dict(index, code=f"{n:06d}", source_ids=[], name="PRIVATE") for n in range(1, 26)]
    draft["sector_rankings"][0].pop("verification_status")
    for key in ("portfolio_snapshot", "stock_daily"):
        draft[key][0].pop("price_basis")
    assert publish(engine, report(**draft), ORIGIN, source="mcp")["success"]
    result = publications(engine, SettingsSnapshot(), days=1, now=NOW, diagnostics=True)
    assert "PRIVATE" not in json.dumps(result)
    check = result["diagnostics"]["post_market"]["latest"]["quality"]
    assert check["zero_usable"] == ["market_indices", "sector_rankings", "closes"]
    assert sorted(check["guidance"]) == sorted(check["zero_usable"])
    assert not check["met"] and len(check["details"]) == check["exclusions"]
    groups = {row["field"]:row for row in check["details"]}
    assert groups["source_ids"]["count"] == groups["source_ids"]["missing_count"] == 25
    assert groups["source_ids"]["indices"] == groups["source_ids"]["missing_indices"] == list(range(20))
    assert groups["verification_status"]["missing_indices"] == [0]
    assert groups["price_basis"]["hint"] and groups["price_basis"]["reason"] == "invalid_basis"


def test_latest_distinguishes_missing_samples_and_not_applicable_from_zero_usable(engine):
    payload = report().model_dump(mode="json")
    payload["data_quality"]["market_indices"] = {"status": "not_applicable"}
    assert publish(engine, report(**payload), ORIGIN, source="mcp")["success"]
    view = publications(engine, SettingsSnapshot(), days=1, now=NOW, diagnostics=True)
    check = view["diagnostics"]["post_market"]["latest"]["quality"]
    assert check["zero_usable"] == []
    assert check["rows"]["market_indices"]["reason"] == "not_applicable"
    assert check["rows"]["sector_rankings"]["reason"] == "no_data"
    assert "不适用" in check["guidance"]["market_indices"]
    assert "没有可核对" in check["guidance"]["sector_rankings"]
