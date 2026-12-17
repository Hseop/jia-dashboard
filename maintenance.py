"""Local SQLite backups. Restore only while the dashboard is stopped."""
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import sys

import app

FILES = ("profiles.sqlite3", "ledger.sqlite3", "history.sqlite3")


def copy_checked(source, target):
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        target.chmod(0o600)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("백업 무결성 검사 실패")


def backup():
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder = app.HOME / "backups" / stamp
    folder.mkdir(parents=True, mode=0o700)
    for name in FILES:
        source = app.HOME / name
        if source.exists():
            copy_checked(source, folder / name)
    (folder / "complete").touch(mode=0o600)
    return folder


def restore(folder):
    if not (folder / "complete").is_file():
        raise ValueError("불완전한 백업")
    sources = [name for name in FILES if (folder / name).is_file()]
    if not sources or any((app.HOME / name).exists() and name not in sources for name in FILES):
        raise ValueError("DB 구성이 다른 백업입니다")
    safety = backup()
    for name in sources:
        copy_checked(folder / name, safety / (name + ".restore"))
    for name in sources:
        os.replace(safety / (name + ".restore"), app.HOME / name)


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) == 1:
        print(backup().name)
    elif len(sys.argv) == 3 and sys.argv[1] == "restore" and Path(sys.argv[2]).name == sys.argv[2]:
        restore(app.HOME / "backups" / sys.argv[2])
    else:
        raise SystemExit("maintenance.py [restore BACKUP_ID]")
