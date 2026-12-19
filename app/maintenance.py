"""Private, bounded online snapshots and read-only volume inventory."""
from contextlib import closing
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
import logging
import os
import storage
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import threading

from db import connect, settings
import workspace

lock = threading.Lock()


def private(path):
    root = path.parent / (path.name + ".local")
    root.mkdir(mode=0o700, exist_ok=True)
    return root


def logger(path):
    log = logging.getLogger("maintenance." + str(path))
    if not log.handlers:
        handler = RotatingFileHandler(private(path)/"events.log", maxBytes=524288, backupCount=3)
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False
    return log


def verify(db):
    if (db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or db.execute("PRAGMA foreign_key_check").fetchone()
            or not db.execute("SELECT 1 FROM sqlite_schema WHERE name='shots'").fetchone()):
        raise ValueError("invalid snapshot")


def snapshot(path, force=False):
    with lock:
        now = datetime.now(timezone.utc)
        dest = private(path) / f"day-{now.weekday()}.sqlite"
        if not force and dest.exists() and datetime.fromtimestamp(
                dest.stat().st_mtime, timezone.utc).date() == now.date():
            return dest
        disk = shutil.disk_usage(path.parent)
        with connect(path) as src:
            size = src.execute("PRAGMA page_count").fetchone()[0] * src.execute("PRAGMA page_size").fetchone()[0]
            if (disk.used + size * 2)*100 >= min(85,settings(path).get("sd_card_warn_percent",85))*disk.total:
                raise OSError("disk limit")
            with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                draft = Path(tmp)/"backup"
                with closing(sqlite3.connect(draft)) as target:
                    src.backup(target, pages=128)
                    target.execute("PRAGMA journal_mode=DELETE")
                    verify(target)
                os.replace(draft, dest)
        return dest


def restore_check(path):
    latest = max(private(path).glob("day-?.sqlite"), key=lambda f:f.stat().st_mtime, default=None)
    if not latest or shutil.disk_usage(path.parent).free < latest.stat().st_size*2:
        raise OSError("no backup or insufficient storage")
    with tempfile.TemporaryDirectory(dir=latest.parent) as tmp:
        copy = shutil.copyfile(latest,Path(tmp)/"drill.db")
        with closing(sqlite3.connect(copy)) as db:
            verify(db)
            return db.execute("SELECT count(*) FROM projects").fetchone()[0]


def inventory(path):
    with connect(path) as db:
        rows = db.execute("SELECT id,filename FROM compositions WHERE confirmed_at IS NOT NULL").fetchall()
    missing = []
    try:
        with workspace.directory() as root:
            for cid, name in rows:
                if not name or Path(name).name != name or name in (".",".."):
                    missing.append(cid)
                    continue
                try:
                    if not stat.S_ISREG(storage.stat(name,dir_fd=root,follow_symlinks=False).st_mode):
                        missing.append(cid)
                except FileNotFoundError:
                    missing.append(cid)
    except OSError:
        return None
    return missing


def tick(path):
    state = workspace.status(path, settings(path))
    result = dict(state, missing=inventory(path) if state["state"]!="unavailable" else None)
    try:
        result["backup"] = int(snapshot(path).stat().st_mtime)
    except (OSError, sqlite3.Error, ValueError):
        result["backup"] = None
    return result
