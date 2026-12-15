import argparse
import getpass
import os
import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from .db import db_path
from .security import password_hash

def main():
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("hash-password")
    sub.add_parser("setup-code")
    backup=sub.add_parser("backup")
    backup.add_argument("--output",required=True)
    args=parser.parse_args()
    if args.command=="hash-password":
        password=getpass.getpass("Password: ")
        if len(password)<10 or password!=getpass.getpass("Confirm: "):
            raise SystemExit("Use matching passwords of at least 10 characters")
        print(password_hash(password))
    elif args.command=="setup-code":
        from .db import make_engine
        from .settings import SettingsStore, SettingsError
        if not db_path().is_file():
            raise SystemExit("Start FinanceDesk first")
        engine = make_engine()
        try:
            store = SettingsStore(engine)
            store.open_existing()
            print(store.setup_code())
        except SettingsError as exc:
            raise SystemExit(exc.code) from None
        finally:
            engine.dispose()
    elif args.command=="backup":
        source=db_path()
        if not source.is_file():
            raise SystemExit("Database not found")
        target=Path(args.output)
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists() or target.resolve()==source.resolve():
            raise SystemExit("Backup target already exists")
        fd=os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        os.close(fd)
        try:
            with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
                src.backup(dst)
                if dst.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
                    raise RuntimeError("Backup integrity check failed")
        except Exception:
            target.unlink(missing_ok=True)
            raise
        print("Backup complete:",target)

if __name__=="__main__":
    main()
