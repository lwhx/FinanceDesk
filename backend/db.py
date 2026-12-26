import os
from pathlib import Path
from sqlalchemy import (MetaData, Table, Column, String, Integer, Text, ForeignKeyConstraint,
                        PrimaryKeyConstraint, Index, create_engine, event)
from sqlalchemy.engine import URL

metadata = MetaData()
reports = Table("reports", metadata,
    Column("trade_date", String(10), primary_key=True),
    Column("report_type", String(32), primary_key=True),
    Column("latest_version", Integer, nullable=False))
versions = Table("report_versions", metadata,
    Column("trade_date", String(10), nullable=False),
    Column("report_type", String(32), nullable=False),
    Column("version", Integer, nullable=False),
    Column("content_hash", String(64), nullable=False),
    Column("generated_at", String(40), nullable=False),
    Column("saved_at", String(40), nullable=False),
    Column("payload", Text, nullable=False),
    PrimaryKeyConstraint("trade_date", "report_type", "version"),
    ForeignKeyConstraint(["trade_date", "report_type"], ["reports.trade_date", "reports.report_type"]))
Index("uq_report_content", versions.c.trade_date, versions.c.report_type,
      versions.c.content_hash, unique=True)
stock_refs = Table("stock_refs", metadata,
    Column("trade_date", String(10), nullable=False),
    Column("report_type", String(32), nullable=False),
    Column("version", Integer, nullable=False),
    Column("section", String(40), nullable=False),
    Column("row_index", Integer, nullable=False),
    Column("market", String(2), nullable=False),
    Column("code", String(6), nullable=False),
    Column("name", String(150), nullable=False),
    PrimaryKeyConstraint("trade_date", "report_type", "version", "section", "row_index"),
    ForeignKeyConstraint(["trade_date","report_type","version"],
                         ["report_versions.trade_date","report_versions.report_type","report_versions.version"]))
Index("ix_stock_symbol", stock_refs.c.market, stock_refs.c.code, stock_refs.c.trade_date)
calendar = Table("trading_calendar", metadata,
    Column("trade_date", String(10), primary_key=True),
    Column("is_open", Integer, nullable=False))
market_tasks = Table("market_tasks", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("scope", Text, nullable=False, unique=True),
    Column("created_at", String(40), nullable=False),
    Column("archived", Integer, nullable=False, server_default="0"))
sessions = Table("sessions", metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("expires_at", Integer, nullable=False))
logs = Table("publish_logs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("saved_at", String(40), nullable=False),
    Column("trade_date", String(10), nullable=False),
    Column("status", String(32), nullable=False),
    Column("version", Integer, nullable=True),
    Column("error_code", String(64), nullable=True),
    Column("source", String(16), nullable=False, server_default="unknown"),
    Column("token_id", Integer, nullable=True),
    Column("token_name", String(100), nullable=True),
    Column("is_test", Integer, nullable=False, server_default="0"),
    Column("report_type", String(32), nullable=False, server_default="post_market"))
Index("ix_publish_session", logs.c.source, logs.c.is_test, logs.c.report_type, logs.c.id)
Index("ix_publish_source_id", logs.c.source, logs.c.id)

backup_runs = Table("backup_runs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("backup_day", String(10), nullable=False),
    Column("trigger", String(16), nullable=False),
    Column("started_at", Integer, nullable=False),
    Column("finished_at", Integer, nullable=True),
    Column("status", String(16), nullable=False),
    Column("filename", String(128), nullable=True),
    Column("size_bytes", Integer, nullable=True),
    Column("sha256", String(64), nullable=True),
    Column("error_code", String(64), nullable=True),
    Column("warning_code", String(64), nullable=True))
Index("ix_backup_day", backup_runs.c.backup_day, backup_runs.c.trigger, backup_runs.c.started_at)

trades = Table("trades", metadata,
    Column("asset_type", String(12), nullable=False, server_default="stock"),
    Column("industry", String(60), nullable=False, server_default=""),
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("client_id", String(36), nullable=False, unique=True),
    Column("trade_date", String(10), nullable=False),
    Column("trade_time", String(8), nullable=False),
    Column("market", String(2), nullable=False),
    Column("code", String(6), nullable=False),
    Column("name", String(150), nullable=False),
    Column("side", String(8), nullable=False),
    Column("quantity", Integer, nullable=False),
    Column("unit_price_cny", String(24), nullable=False),
    Column("fee_cny", String(24), nullable=False),
    Column("note", Text, nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("voided_at", String(40), nullable=True),
    Column("void_reason", String(500), nullable=True))
Index("ix_trades_symbol_order", trades.c.market, trades.c.code, trades.c.trade_date,
      trades.c.trade_time, trades.c.id)
Index("ix_trades_day_order", trades.c.trade_date, trades.c.trade_time, trades.c.id)

backtest_datasets = Table("backtest_datasets", metadata,
    Column("id", String(64), primary_key=True),
    Column("market", String(2), nullable=False),
    Column("code", String(6), nullable=False),
    Column("name", String(150), nullable=False),
    Column("source", String(200), nullable=False),
    Column("signal_basis", String(24), nullable=False),
    Column("start_date", String(10), nullable=False),
    Column("end_date", String(10), nullable=False),
    Column("bar_count", Integer, nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("payload", Text, nullable=False))
backtest_runs = Table("backtest_runs", metadata,
    Column("id", String(64), primary_key=True),
    Column("dataset_id", String(64), nullable=False),
    Column("strategy", String(40), nullable=False),
    Column("start_date", String(10), nullable=False),
    Column("end_date", String(10), nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("payload", Text, nullable=False),
    ForeignKeyConstraint(["dataset_id"], ["backtest_datasets.id"]))
Index("ix_backtest_runs_created", backtest_runs.c.created_at)

monitor_incidents = Table("monitor_incidents", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("incident_key", String(100), nullable=False),
    Column("kind", String(40), nullable=False),
    Column("subject", String(40), nullable=False),
    Column("message", Text, nullable=False),
    Column("state", String(16), nullable=False),
    Column("first_seen", Integer, nullable=False),
    Column("last_seen", Integer, nullable=False),
    Column("finished_at", Integer, nullable=True))
Index("ix_monitor_incident_state", monitor_incidents.c.state, monitor_incidents.c.incident_key)
notification_batches = Table("notification_batches", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("channel", String(16), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("incident_ids", Text, nullable=False),
    Column("message", Text, nullable=False),
    Column("status", String(16), nullable=False),
    Column("created_at", Integer, nullable=False),
    Column("next_attempt", Integer, nullable=False),
    Column("attempts", Integer, nullable=False),
    Column("last_error", String(64), nullable=True),
    Column("finished_at", Integer, nullable=True))
Index("ix_notification_queue", notification_batches.c.channel, notification_batches.c.status,
      notification_batches.c.next_attempt)
notification_attempts = Table("notification_attempts", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("batch_id", Integer, nullable=False),
    Column("channel", String(16), nullable=False),
    Column("attempted_at", Integer, nullable=False),
    Column("status", String(16), nullable=False),
    Column("error_code", String(64), nullable=True),
    ForeignKeyConstraint(["batch_id"], ["notification_batches.id"]))
Index("ix_notification_daily", notification_attempts.c.channel, notification_attempts.c.attempted_at)

admin_users = Table("admin_users", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("username", String(100), nullable=False, unique=True),
    Column("password_hash", String(256), nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("updated_at", String(40), nullable=False))

app_settings = Table("app_settings", metadata,
    Column("key", String(100), primary_key=True),
    Column("value", Text, nullable=False),
    Column("is_secret", Integer, nullable=False, server_default="0"),
    Column("updated_at", String(40), nullable=False))

portfolio_syncs = Table("portfolio_syncs", metadata,
    Column("version", Integer, primary_key=True),
    Column("as_of", String(10), nullable=False),
    Column("saved_at", String(40), nullable=False),
    Column("source", String(16), nullable=False),
    Column("actor", String(40), nullable=False),
    Column("report_version", Integer),
    Column("positions", Text, nullable=False),
    Column("confirmation", String(64), nullable=False, unique=True))

mcp_tokens = Table("mcp_tokens", metadata,
    Column("scopes", String(256), nullable=False, server_default="reports.write"),
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("legacy_id", String(40), nullable=True),
    Column("name", String(100), nullable=False),
    Column("kind", String(20), nullable=False, server_default="bearer"),
    Column("token_prefix", String(16), nullable=False),
    Column("token_hash", String(64), nullable=False, unique=True),
    Column("status", String(16), nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("expires_at", String(40), nullable=True),
    Column("last_used_at", String(40), nullable=True),
    Column("revoked_at", String(40), nullable=True))
Index("ix_mcp_tokens_status", mcp_tokens.c.status, mcp_tokens.c.id)


oauth_clients = Table("oauth_clients", metadata,
    Column("default_scope", String(256), nullable=False, server_default="reports.write"),
    Column("client_id", String(64), primary_key=True),
    Column("issuer", Text, nullable=False),
    Column("redirect_uri", Text, nullable=False),
    Column("secret_hash", String(64), nullable=False))

oauth_credentials = Table("oauth_credentials", metadata,
    Column("digest", String(64), primary_key=True),
    Column("kind", String(12), nullable=False),
    Column("family", String(64), nullable=False, index=True),
    Column("expires", Integer, nullable=False, index=True),
    Column("scope", String(256), nullable=False),
    Column("challenge", String(43)),
    Column("state", Text))


oauth_events = Table("oauth_events", metadata,
    Column("id", Integer, primary_key=True),
    Column("occurred_at", Integer, nullable=False),
    Column("event", String(32), nullable=False),
    Column("grant_ref", String(16)),
    Column("error_code", String(64)),
    Column("expires", Integer),
    Column("access_scope", String(256)))

legacy_tests = Table("legacy_tests", metadata,
    Column("trade_date", String(10), primary_key=True),
    Column("version", Integer, primary_key=True))


def backup_integrity_ok(conn):
    """Check a SQLite backup, including references omitted by integrity_check."""
    return (conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            and conn.execute("PRAGMA foreign_key_check").fetchone() is None)


def db_path():
    return Path(os.environ.get("FINANCEDESK_DB", "data/financedesk.sqlite3")).resolve()


def make_engine(path=None):
    p = Path(path or db_path())
    p.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(p)), connect_args={"timeout": 10})
    @event.listens_for(engine, "connect")
    def configure(conn, _):
        cursor = conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=10000")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=FULL")
        cursor.close()
    return engine


def _provenance():
    return [Column("provider", String(120), nullable=False),
            Column("tool", String(120), nullable=False),
            Column("acquired_at", String(40), nullable=False),
            Column("actor", String(40), nullable=False)]


calendar_sources = Table("calendar_sources", metadata,
    Column("trade_date", String(10), primary_key=True), *_provenance())

market_daily = Table("market_daily", metadata,
    Column("market", String(2), primary_key=True),
    Column("code", String(6), primary_key=True),
    Column("trade_date", String(10), primary_key=True),
    Column("open", String(24)), Column("high", String(24)),
    Column("low", String(24)), Column("close", String(24), nullable=False),
    Column("volume", Integer), *_provenance(), Column("field_sources", Text))
Index("ix_market_daily_date", market_daily.c.trade_date)

# Reports staged by the local administrator. Keep at most one active job per slot.
scheduled_reports = Table("scheduled_reports", metadata,
    Column("id", Integer, primary_key=True),
    Column("trade_date", String(10), nullable=False),
    Column("report_type", String(32), nullable=False),
    Column("run_at", Integer, nullable=False),
    Column("created_at", Integer, nullable=False),
    Column("status", String(16), nullable=False),
    Column("payload", Text),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("next_attempt", Integer, nullable=False),
    Column("last_error", String(64)),
    Column("finished_at", Integer),
    Column("version", Integer),
    Column("result", String(24)))
Index("uq_scheduled_slot", scheduled_reports.c.trade_date, scheduled_reports.c.report_type,
      unique=True, sqlite_where=scheduled_reports.c.status.in_(("pending", "running")))
Index("ix_scheduled_due", scheduled_reports.c.status, scheduled_reports.c.next_attempt)

# One immutable publication decision, followed by optional admin-requested retry batches.
publication_deliveries = Table("publication_deliveries", metadata,
    Column("id", Integer, primary_key=True),
    Column("trade_date", String(10), nullable=False),
    Column("report_type", String(32), nullable=False),
    Column("version", Integer, nullable=False),
    Column("decision", String(24), nullable=False),
    Column("created_at", Integer, nullable=False),
    Column("batch_id", Integer))
Index("ix_publication_delivery", publication_deliveries.c.trade_date,
      publication_deliveries.c.report_type, publication_deliveries.c.version)
Index("uq_publication_batch", publication_deliveries.c.batch_id, unique=True)
