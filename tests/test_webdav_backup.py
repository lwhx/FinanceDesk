from datetime import datetime, time, timedelta
from pathlib import Path
import sqlite3
from xml.sax.saxutils import escape

import httpx
import pytest
from sqlalchemy import insert, select
from backend.db import make_engine, metadata, backup_runs, reports, sessions, versions, notification_batches, notification_attempts
from backend.schemas import SH
from backend.webdav_backup import (BackupConfig, BackupError, WebDAV, backup_to_webdav,
    restore_to_file, encrypt_file, decrypt_file, digest_file, check_database)
from backend.backup_scheduler import BackupManager


class FakeDAV:
    def __init__(self):
        self.files = {}
        self.calls = []
        self.corrupt = False
        self.fail_put = False
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request):
        method = request.method
        name = request.url.path.removeprefix("/backup/")
        self.calls.append((method, name))
        assert request.headers["authorization"].startswith("Basic ")
        if method == "PUT":
            if self.fail_put:
                return httpx.Response(507)
            assert request.headers["if-none-match"] == "*"
            self.files[name] = request.read()
            assert int(request.headers["content-length"]) == len(self.files[name])
            return httpx.Response(201)
        if method == "MOVE":
            assert request.headers["overwrite"] == "F"
            dest = httpx.URL(request.headers["destination"]).path.removeprefix("/backup/")
            if dest in self.files:
                return httpx.Response(412)
            self.files[dest] = self.files.pop(name)
            return httpx.Response(201)
        if method == "GET":
            if name not in self.files:
                return httpx.Response(404)
            data = self.files[name]
            if self.corrupt:
                data = data[:-1] + bytes([data[-1] ^ 1])
            return httpx.Response(200, stream=httpx.ByteStream(data))
        if method == "DELETE":
            if name not in self.files:
                return httpx.Response(404)
            del self.files[name]
            return httpx.Response(204)
        if method == "PROPFIND":
            assert request.headers["depth"] == "1"
            hrefs = ["/backup/" + n for n in self.files] + [
                "/other/financedesk-v1-20200101T000000Z-"+"c"*24+".sqlite3.enc"]
            elements = "".join(
                "<D:response><D:href>"+escape(href)+"</D:href><D:propstat>"
                "<D:prop><D:resourcetype/></D:prop><D:status>HTTP/1.1 200 OK</D:status>"
                "</D:propstat></D:response>" for href in hrefs)
            return httpx.Response(207, content=('<D:multistatus xmlns:D="DAV:">'+elements+'</D:multistatus>').encode())
        raise AssertionError(method)


@pytest.fixture
def config():
    return BackupConfig("https://dav.example.invalid/backup/", "test-user", "test-password", b"k"*32)


@pytest.fixture
def db(tmp_path):
    engine = make_engine(tmp_path/"archive.sqlite3")
    metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO alembic_version VALUES ('0005_monitoring')")
        conn.execute(insert(reports).values(trade_date="2026-01-05", report_type="daily_market", latest_version=1))
        conn.execute(insert(versions).values(trade_date="2026-01-05",report_type="daily_market",
            version=1,content_hash="a"*64,generated_at="2026-01-05T20:30:00+08:00",
            saved_at="2026-01-05T20:30:00+08:00",payload="{}"))
        conn.execute(insert(sessions).values(token_hash="private-session-hash", expires_at=9999999999))
    yield engine, Path(engine.url.database)
    engine.dispose()


def test_encrypted_roundtrip_with_online_sqlite_snapshot(config, db, tmp_path):
    engine, path = db
    dav = FakeDAV()
    # Keep a live connection while online backup includes committed WAL data.
    with engine.connect():
        result = backup_to_webdav(path, config, transport=dav.transport)
    name = result["filename"]
    assert list(dav.files) == [name]
    assert b"private-session-hash" not in dav.files[name]
    assert result["size_bytes"] == len(dav.files[name])
    assert result["warning_code"] is None
    assert ("GET",name) in dav.calls
    with WebDAV(config, transport=dav.transport) as client:
        assert client.list_backups() == [name]
    restored = tmp_path/"restore.sqlite3"
    restore_to_file(config, name, restored, transport=dav.transport)
    with sqlite3.connect(restored) as conn:
        assert conn.execute("SELECT trade_date FROM reports").fetchone()[0]=="2026-01-05"
        assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0]==0
        assert conn.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    with pytest.raises(BackupError, match="restore_target_exists_or_live"):
        restore_to_file(config, name, restored, transport=dav.transport)
    with engine.connect() as conn:
        assert conn.execute(select(sessions)).first() is not None


def test_tamper_and_wrong_key(config, tmp_path):
    raw, enc, out = [tmp_path/n for n in ("raw","enc","out")]
    raw.write_bytes(b"private data"*1000)
    encrypt_file(raw,enc,config.key)
    with pytest.raises(BackupError, match="backup_authentication_failed"):
        decrypt_file(enc,out,b"x"*32)
    assert not out.exists()
    data=bytearray(enc.read_bytes())
    data[-1]^=1
    enc.write_bytes(data)
    with pytest.raises(BackupError, match="backup_authentication_failed"):
        decrypt_file(enc,out,config.key)
    assert not out.exists()


def test_failed_verification_never_prunes(config, db):
    from dataclasses import replace
    _, path = db
    dav = FakeDAV()
    old = "financedesk-v1-20200101T000000Z-"+"a"*24+".sqlite3.enc"
    dav.files[old]=b"keep me"
    dav.corrupt=True
    with pytest.raises(BackupError,match="remote_verification_failed"):
        backup_to_webdav(path,replace(config,keep=1),[old],transport=dav.transport)
    assert old in dav.files
    assert ("DELETE",old) not in dav.calls
    assert not any(n.endswith(".uploading") for n in dav.files)


def test_retention_only_known_verified_files(config, db):
    from dataclasses import replace
    _, path = db
    dav=FakeDAV()
    old="financedesk-v1-20200101T000000Z-"+"a"*24+".sqlite3.enc"
    unknown="financedesk-v1-20200102T000000Z-"+"b"*24+".sqlite3.enc"
    dav.files.update({old:b"old",unknown:b"unknown","personal.txt":b"unrelated"})
    result=backup_to_webdav(path,replace(config,keep=1),[old],transport=dav.transport)
    assert old not in dav.files
    assert set(dav.files)=={result["filename"],unknown,"personal.txt"}


def test_schedule_retry_and_no_duplicate(config, db, monkeypatch):
    from dataclasses import replace
    engine,_=db
    manager=BackupManager(engine,config=replace(config,at=time(0,0)))
    calls=[]
    def backup(*args):
        calls.append(1)
        return {"filename":"financedesk-v1-20260105T030000Z-"+"a"*24+".sqlite3.enc",
                "size_bytes":123,"sha256":"a"*64,"warning_code":None}
    monkeypatch.setattr("backend.backup_scheduler.backup_to_webdav",backup)
    assert manager.run_once("scheduled")["status"]=="success"
    assert manager.run_once("scheduled")["status"]=="skipped"
    assert len(calls)==1
    assert manager.status()["runs"][0]["status"]=="success"
    now=datetime.now(SH)+timedelta(days=1)
    with engine.begin() as conn:
        conn.execute(insert(backup_runs).values(backup_day=now.date().isoformat(),
            trigger="scheduled",started_at=int(now.timestamp())-120,
            finished_at=int(now.timestamp())-60,status="failed"))
    assert not manager.due(now)
    later=now+timedelta(seconds=901)
    # Avoid calendar rollover in the test when run near midnight.
    if later.date()==now.date():
        assert manager.due(later)


def test_config_rejects_insecure_url_and_bad_key(monkeypatch):
    import base64
    monkeypatch.setenv("WEBDAV_URL","http://dav.example.invalid/backup")
    monkeypatch.setenv("WEBDAV_USERNAME","user")
    monkeypatch.setenv("WEBDAV_PASSWORD","password")
    monkeypatch.setenv("WEBDAV_BACKUP_KEY",base64.urlsafe_b64encode(b"x"*32).decode())
    with pytest.raises(BackupError,match="invalid_webdav_config"):
        BackupConfig.from_env()
    monkeypatch.setenv("WEBDAV_URL","https://dav.example.invalid/backup")
    assert BackupConfig.from_env().url.endswith("/backup/")
    monkeypatch.setenv("WEBDAV_BACKUP_KEY","not-a-key")
    with pytest.raises(BackupError,match="invalid_webdav_config"):
        BackupConfig.from_env()


def test_decrypt_does_not_remove_existing_file(config,tmp_path):
    raw,enc,out=[tmp_path/n for n in ("raw","enc","out")]
    raw.write_bytes(b"test plaintext")
    encrypt_file(raw,enc,config.key)
    out.write_bytes(b"existing unrelated file")
    with pytest.raises(FileExistsError):
        decrypt_file(enc,out,config.key)
    assert out.read_bytes()==b"existing unrelated file"


def test_restore_schema_and_report_pointer_validation(db):
    _,path=db
    with sqlite3.connect(path) as conn:
        assert check_database(conn)=="0005_monitoring"
        conn.execute("UPDATE reports SET latest_version=2")
        with pytest.raises(BackupError,match="database_integrity_failed"):
            check_database(conn)
        conn.execute("UPDATE reports SET latest_version=1")
        conn.execute("UPDATE alembic_version SET version_num='future_version'")
        with pytest.raises(BackupError,match="unsupported_backup_schema"):
            check_database(conn)
        conn.execute("UPDATE alembic_version SET version_num='0005_monitoring'")
        conn.execute("DROP TABLE notification_attempts")
        with pytest.raises(BackupError,match="not_financedesk_database"):
            check_database(conn)


def test_restored_notification_queue_cannot_resend(config,db,tmp_path):
    engine,path=db
    with engine.begin() as conn:
        batch=conn.execute(insert(notification_batches).values(
            channel="telegram",kind="alert",incident_ids="[]",message="fixture",
            status="sending",created_at=1,next_attempt=2,attempts=1)).inserted_primary_key[0]
        conn.execute(insert(notification_attempts).values(batch_id=batch,channel="telegram",
            attempted_at=2,status="sending"))
    dav=FakeDAV()
    result=backup_to_webdav(path,config,transport=dav.transport)
    restored=tmp_path/"restored.sqlite3"
    restore_to_file(config,result["filename"],restored,transport=dav.transport)
    with sqlite3.connect(restored) as conn:
        assert conn.execute("SELECT status,last_error FROM notification_batches").fetchone()==("expired","restored_queue")
        assert conn.execute("SELECT status,error_code FROM notification_attempts").fetchone()==("unknown","restored_queue")
    with engine.connect() as conn:
        assert conn.execute(select(notification_batches.c.status)).scalar_one()=="sending"


@pytest.mark.parametrize("revision", ["0009_chatgpt_oauth", "0010_reliable_reports", "0011_market_sessions", "0012_mcp_portfolio", "0013_market_data", "0014_asset_types", "0015_publication_center", "0016_market_provenance", "0017_market_tasks", "0018_oauth_access_scope"])
def test_restored_oauth_backup_requires_reauthorization(config, db, tmp_path, revision):
    engine, path = db
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE alembic_version SET version_num=?", (revision,))
        if revision >= "0010_reliable_reports":
            conn.exec_driver_sql("INSERT INTO oauth_events(occurred_at,event) VALUES (123,'configured')")
        conn.exec_driver_sql("INSERT INTO oauth_clients (client_id,issuer,redirect_uri,secret_hash) VALUES ('fixture','issuer','redirect','hash')")
        conn.exec_driver_sql("""INSERT INTO oauth_credentials (digest,kind,family,expires,scope)
                               VALUES ('test','refresh','test',9999999999,'reports.write')""")
    dav = FakeDAV()
    name = backup_to_webdav(path, config, transport=dav.transport)["filename"]
    restored = tmp_path / "oauth.sqlite3"
    restore_to_file(config, name, restored, transport=dav.transport)
    with sqlite3.connect(restored) as conn:
        assert check_database(conn) == revision
        if revision >= "0010_reliable_reports":
            assert conn.execute("SELECT count(*) FROM oauth_events").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM reports").fetchone()[0] == 1
        for table in ("oauth_clients", "oauth_credentials"):
            assert conn.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0


def test_restoring_does_not_reactivate_scheduled_jobs(config, db, tmp_path):
    engine, path = db
    with engine.begin() as c:
        c.exec_driver_sql("UPDATE alembic_version SET version_num='0015_publication_center'")
        for kind, status in [("intraday", "pending"), ("post_market", "running")]:
            c.exec_driver_sql("""INSERT INTO scheduled_reports
                (trade_date,report_type,run_at,created_at,status,payload,next_attempt)
                VALUES ('2026-01-05',?,12,1,?,'ciphertext',12)""", (kind, status))
    dav = FakeDAV()
    name = backup_to_webdav(path, config, transport=dav.transport)["filename"]
    restored = tmp_path / "schedule.sqlite3"
    restore_to_file(config, name, restored, transport=dav.transport)
    with sqlite3.connect(restored) as c:
        assert c.execute("SELECT status,last_error,payload FROM scheduled_reports").fetchall() == [
            ("cancelled", "restored_queue", None)] * 2
    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT count(*) FROM scheduled_reports WHERE payload IS NOT NULL").scalar() == 2


def test_local_restore_stages_separate_copy_without_replaying_jobs(db, tmp_path, monkeypatch):
    from backend.webdav_backup import restore_local_to_file
    engine, path = db
    with engine.begin() as c:
        c.exec_driver_sql("UPDATE alembic_version SET version_num='0015_publication_center'")
        c.exec_driver_sql("""INSERT INTO scheduled_reports
            (trade_date,report_type,run_at,created_at,status,payload,next_attempt)
            VALUES ('2026-01-05','post_market',12,1,'pending','ciphertext',12)""")
        c.exec_driver_sql("""INSERT INTO notification_batches
            (channel,kind,incident_ids,message,status,created_at,next_attempt,attempts)
            VALUES ('serverchan','report','[]','{}','pending',1,2,0)""")
    staged = tmp_path / "restored.db"
    monkeypatch.setenv("FINANCEDESK_DB", str(staged))
    with pytest.raises(BackupError):
        restore_local_to_file(path, staged)
    monkeypatch.setenv("FINANCEDESK_DB", str(path))
    restore_local_to_file(path, staged)
    with pytest.raises(BackupError):
        restore_local_to_file(path, staged)
    with sqlite3.connect(staged) as c:
        assert c.execute("SELECT status,payload FROM scheduled_reports").fetchone() == ("cancelled", None)
        assert c.execute("SELECT status FROM notification_batches").fetchone() == ("expired",)
        assert c.execute("SELECT count(*) FROM sessions").fetchone() == (0,)
        assert check_database(c) == "0015_publication_center"
    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT status,payload FROM scheduled_reports").one() == ("pending", "ciphertext")
