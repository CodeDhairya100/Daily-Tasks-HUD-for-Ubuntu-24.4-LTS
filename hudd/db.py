"""SQLite layer: connection, versioned migrations, transactions, crash recovery."""
import glob
import logging
import os
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

log = logging.getLogger("hud.db")

PRIO = "('critical','high','medium','low')"

MIGRATIONS = [
    # ---- v1 ----
    f"""
    CREATE TABLE projects (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        deadline TEXT,
        priority TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN {PRIO}),
        status TEXT NOT NULL DEFAULT 'active'
            CHECK (status IN ('active','paused','completed','archived')),
        created_at TEXT NOT NULL
    );
    CREATE TABLE tasks (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL DEFAULT 'misc',
        priority TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN {PRIO}),
        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','done')),
        planned_date TEXT,              -- NULL = backlog / project pool
        due_date TEXT,
        scheduled_time TEXT,
        est_minutes INTEGER,
        project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
        parent_id TEXT REFERENCES tasks(id) ON DELETE CASCADE,
        sort_order REAL NOT NULL DEFAULT 0,
        carried_from TEXT,
        carry_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        completed_at TEXT
    );
    CREATE INDEX idx_tasks_plan ON tasks(planned_date, status);
    CREATE INDEX idx_tasks_due ON tasks(due_date);
    CREATE INDEX idx_tasks_project ON tasks(project_id);
    CREATE INDEX idx_tasks_completed ON tasks(completed_at);
    CREATE INDEX idx_tasks_parent ON tasks(parent_id);
    CREATE TABLE daily_records (
        date TEXT PRIMARY KEY,
        planned INTEGER NOT NULL DEFAULT 0,
        completed INTEGER NOT NULL DEFAULT 0,
        unfinished INTEGER NOT NULL DEFAULT 0,
        on_time INTEGER NOT NULL DEFAULT 0,
        planned_weight REAL NOT NULL DEFAULT 0,
        score REAL NOT NULL DEFAULT 0,
        all_done_at TEXT,
        finalized INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE focus_sessions (
        id TEXT PRIMARY KEY,
        task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
        start_time TEXT NOT NULL,
        end_time TEXT,
        planned_minutes INTEGER NOT NULL,
        completed INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_focus_start ON focus_sessions(start_time);
    CREATE TABLE reminders (
        id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        fire_at TEXT NOT NULL,
        fired INTEGER NOT NULL DEFAULT 0,
        UNIQUE (task_id, kind, fire_at)   -- prevents duplicate notifications
    );
    CREATE INDEX idx_reminders_due ON reminders(fired, fire_at);
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """,
]

SCHEMA_VERSION = len(MIGRATIONS)


def default_db_path() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "ubuntu-hud", "hud.db")


class Database:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.RLock()
        self._depth = 0
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        try:
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys=ON")
            if path != ":memory:":
                self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=FULL")
            self.conn.execute("PRAGMA busy_timeout=5000")
            self._migrate()
        except Exception:
            self.conn.close()
            raise

    def _migrate(self):
        current = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if current > SCHEMA_VERSION:
            raise sqlite3.DatabaseError(
                f"database schema v{current} is newer than this app (v{SCHEMA_VERSION})")
        for version in range(current + 1, SCHEMA_VERSION + 1):
            log.info("migrating database to v%d", version)
            try:
                self.conn.executescript(
                    f"BEGIN IMMEDIATE;\n{MIGRATIONS[version - 1]}\nPRAGMA user_version={version};\nCOMMIT;")
            except Exception:
                if self.conn.in_transaction:
                    self.conn.execute("ROLLBACK")
                raise

    @contextmanager
    def tx(self):
        """Atomic transaction; nested use joins the outer one."""
        with self.lock:
            outer = self._depth == 0
            if outer:
                self.conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self.conn
            except BaseException:
                self._depth -= 1
                if outer:
                    self.conn.execute("ROLLBACK")
                raise
            else:
                self._depth -= 1
                if outer:
                    self.conn.execute("COMMIT")

    def close(self):
        with self.lock:
            try:
                if self.path != ":memory:":
                    self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                self.conn.close()


def latest_snapshot(backup_dir):
    if not backup_dir:
        return None
    files = sorted(glob.glob(os.path.join(backup_dir, "hud-*.db")))
    return files[-1] if files else None


def _try_open(path):
    db = Database(path)
    result = db.conn.execute("PRAGMA quick_check").fetchone()[0]
    if result != "ok":
        db.conn.close()
        raise sqlite3.DatabaseError(f"quick_check failed: {result}")
    return db


def open_database(path: str, backup_dir: str = None) -> Database:
    """Open the DB; if corrupt, quarantine it and restore the latest snapshot."""
    try:
        return _try_open(path)
    except sqlite3.DatabaseError as exc:
        log.error("database unusable (%s); attempting recovery", exc)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(path + suffix):
            os.replace(path + suffix, f"{path}.corrupt-{stamp}{suffix}")
    snap = latest_snapshot(backup_dir)
    if snap:
        shutil.copy2(snap, path)
        try:
            db = _try_open(path)
            log.warning("restored database from snapshot %s", snap)
            return db
        except sqlite3.DatabaseError:
            log.error("snapshot %s also unusable", snap)
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(path + suffix):
                    os.remove(path + suffix)
    log.warning("starting with a fresh database")
    return Database(path)
