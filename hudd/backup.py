"""JSON export/import and rolling SQLite snapshots."""
import glob
import json
import logging
import os
import sqlite3
from datetime import datetime

from .common import ValidationError, iso
from .db import SCHEMA_VERSION

log = logging.getLogger("hud.backup")
FORMAT = "ubuntu-hud-backup"
# Insert order respects foreign keys; deletes run in reverse.
TABLES = ["projects", "tasks", "daily_records", "focus_sessions", "reminders", "settings"]


def _columns(conn, table):
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def export_json(db, now=datetime.now) -> dict:
    with db.lock:
        tables = {t: [dict(r) for r in db.conn.execute(f"SELECT * FROM {t}")] for t in TABLES}
    return {"format": FORMAT, "version": 1, "schema_version": SCHEMA_VERSION,
            "exported_at": iso(now()), "tables": tables}


def import_json(db, data: dict) -> dict:
    """Replace all data with a backup. All-or-nothing; validates before touching anything."""
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValidationError("not an ubuntu-hud backup file")
    if data.get("schema_version", 0) > SCHEMA_VERSION:
        raise ValidationError("backup was made by a newer version of the app")
    tables = data.get("tables")
    if not isinstance(tables, dict):
        raise ValidationError("backup has no tables")
    cols = {t: set(_columns(db.conn, t)) for t in TABLES}
    for t in TABLES:
        for row in tables.get(t, []):
            if not isinstance(row, dict) or not set(row) <= cols[t]:
                raise ValidationError(f"backup table {t!r} has unexpected columns")
    counts = {}
    with db.tx() as c:
        for t in reversed(TABLES):
            c.execute(f"DELETE FROM {t}")
        for t in TABLES:
            rows = tables.get(t, [])
            if t == "tasks":  # parents before subtasks
                rows = sorted(rows, key=lambda r: r.get("parent_id") is not None)
            for row in rows:
                keys = list(row)
                c.execute(f"INSERT INTO {t}({','.join(keys)}) VALUES({','.join('?' * len(keys))})",
                          [row[k] for k in keys])
            counts[t] = len(rows)
    return counts


def snapshot(db, directory, keep=7, now=datetime.now) -> str:
    os.makedirs(directory, exist_ok=True)
    dest = os.path.join(directory, f"hud-{now().strftime('%Y%m%d-%H%M%S')}.db")
    out = sqlite3.connect(dest)
    try:
        with db.lock:
            db.conn.backup(out)
    finally:
        out.close()
    for old in sorted(glob.glob(os.path.join(directory, "hud-*.db")))[:-keep]:
        os.remove(old)
    return dest


def snapshot_daily(db, directory, keep=7, now=datetime.now):
    """At most one automatic snapshot per calendar day."""
    stamp = now().strftime("%Y%m%d")
    if glob.glob(os.path.join(directory, f"hud-{stamp}-*.db")):
        return None
    return snapshot(db, directory, keep, now)
