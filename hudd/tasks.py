"""Task engine: CRUD, subtasks, filtering, ordering, day summary."""
from datetime import datetime, timedelta

from .common import (CATEGORIES, PRIORITY_WEIGHT, NotFound, ValidationError, iso,
                     new_id, norm_date, norm_due, norm_int, norm_time)

_UNSET = object()
EDITABLE = {"title", "description", "category", "priority", "due_date", "scheduled_time",
            "est_minutes", "project_id", "planned_date"}


class TaskService:
    def __init__(self, db, settings, now=datetime.now):
        self.db = db
        self.settings = settings
        self.now = now

    # ---- time helpers -------------------------------------------------
    def today(self) -> str:
        """Current logical day, honouring the configurable daily reset time."""
        h, m = map(int, self.settings.get("daily_reset_time").split(":"))
        return (self.now() - timedelta(hours=h, minutes=m)).date().isoformat()

    def _now_iso(self):
        return iso(self.now())

    # ---- validation ---------------------------------------------------
    def _clean(self, f: dict) -> dict:
        out = {}
        if "title" in f:
            title = (f["title"] or "").strip()
            if not title:
                raise ValidationError("title is required")
            if len(title) > 200:
                raise ValidationError("title too long (max 200)")
            out["title"] = title
        if "description" in f:
            out["description"] = (f["description"] or "").strip()
        if "category" in f:
            if f["category"] not in CATEGORIES:
                raise ValidationError(f"category must be one of {sorted(CATEGORIES)}")
            out["category"] = f["category"]
        if "priority" in f:
            if f["priority"] not in PRIORITY_WEIGHT:
                raise ValidationError(f"priority must be one of {sorted(PRIORITY_WEIGHT)}")
            out["priority"] = f["priority"]
        if "due_date" in f:
            out["due_date"] = norm_due(f["due_date"])
        if "planned_date" in f:
            out["planned_date"] = norm_date(f["planned_date"])
        if "scheduled_time" in f:
            out["scheduled_time"] = norm_time(f["scheduled_time"])
        if "est_minutes" in f:
            out["est_minutes"] = norm_int(f["est_minutes"], 1, 24 * 60, "est_minutes")
        if "project_id" in f:
            pid = f["project_id"] or None
            if pid and not self.db.conn.execute(
                    "SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
                raise NotFound(f"project {pid} not found")
            out["project_id"] = pid
        return out

    # ---- reads --------------------------------------------------------
    def _row(self, task_id):
        row = self.db.conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise NotFound(f"task {task_id} not found")
        return row

    def get(self, task_id) -> dict:
        t = dict(self._row(task_id))
        t["subtasks"] = self._subtasks_of([t["id"]]).get(t["id"], [])
        return t

    def _subtasks_of(self, ids):
        if not ids:
            return {}
        q = ",".join("?" * len(ids))
        rows = self.db.conn.execute(
            f"SELECT * FROM tasks WHERE parent_id IN ({q}) ORDER BY sort_order, created_at", ids)
        out = {}
        for r in rows:
            out.setdefault(r["parent_id"], []).append(dict(r))
        return out

    def list(self, planned_date=None, planned_from=None, planned_to=None, backlog=False,
             status=None, priority=None, category=None, project_id=None, search=None,
             overdue=False, carried=False, with_subtasks=True, limit=None) -> list:
        where, args = ["parent_id IS NULL"], []
        if planned_date:
            where.append("planned_date=?"); args.append(norm_date(planned_date))
        if planned_from:
            where.append("planned_date>=?"); args.append(norm_date(planned_from))
        if planned_to:
            where.append("planned_date<=?"); args.append(norm_date(planned_to))
        if backlog:
            where.append("planned_date IS NULL")
        if status:
            where.append("status=?"); args.append(status)
        if priority:
            where.append("priority=?"); args.append(priority)
        if category:
            where.append("category=?"); args.append(category)
        if project_id:
            where.append("project_id=?"); args.append(project_id)
        if search:
            esc = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("(title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')")
            args += [f"%{esc}%"] * 2
        if overdue:
            where.append("status='pending' AND due_date IS NOT NULL AND due_date<?")
            args.append(self._now_iso())
        if carried:
            where.append("carry_count>0")
        sql = "SELECT * FROM tasks WHERE " + " AND ".join(where) + " ORDER BY sort_order, created_at"
        if limit:
            sql += f" LIMIT {int(limit)}"
        tasks = [dict(r) for r in self.db.conn.execute(sql, args)]
        if with_subtasks:
            subs = self._subtasks_of([t["id"] for t in tasks])
            for t in tasks:
                t["subtasks"] = subs.get(t["id"], [])
        return tasks

    def summary(self, date=None) -> dict:
        date = norm_date(date) or self.today()
        rows = [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM tasks WHERE planned_date=? AND parent_id IS NULL", (date,))]
        total = len(rows)
        pending = [t for t in rows if t["status"] == "pending"]
        done = total - len(pending)
        now_hm = self.now().strftime("%H:%M")
        now_iso = self._now_iso()

        def key(t):
            if t["scheduled_time"] and t["scheduled_time"] >= now_hm:
                return (0, t["scheduled_time"], 0, 0)
            return (1, "", -PRIORITY_WEIGHT[t["priority"]], t["sort_order"])

        nxt = min(pending, key=key) if pending else None
        rec = self.db.conn.execute(
            "SELECT all_done_at FROM daily_records WHERE date=?", (date,)).fetchone()
        all_done = total > 0 and not pending
        by_prio = {p: sum(1 for t in pending if t["priority"] == p) for p in PRIORITY_WEIGHT}
        return {
            "date": date, "total": total, "done": done, "pending": len(pending),
            "percent": round(100 * done / total, 1) if total else 0.0,
            "all_done": all_done,
            "all_done_at": rec["all_done_at"] if (rec and all_done) else None,
            "next_task": nxt,
            "overdue": sum(1 for t in pending if t["due_date"] and t["due_date"] < now_iso),
            "carried": sum(1 for t in pending if t["carry_count"] > 0),
            "pending_by_priority": by_prio,
        }

    # ---- writes -------------------------------------------------------
    def add(self, title, planned_date=_UNSET, parent_id=None, **fields) -> dict:
        """Add a task. planned_date defaults to today; pass None for backlog/project pool."""
        unknown = set(fields) - EDITABLE
        if unknown:
            raise ValidationError(f"unknown fields: {sorted(unknown)}")
        fields["title"] = title
        clean = self._clean(fields)
        clean.setdefault("category", "misc")
        clean.setdefault("priority", "medium")
        clean["planned_date"] = (self.today() if planned_date is _UNSET
                                 else norm_date(planned_date))
        if parent_id:
            parent = self._row(parent_id)
            if parent["parent_id"]:
                raise ValidationError("subtasks cannot have subtasks")
            clean["planned_date"] = parent["planned_date"]
            clean["project_id"] = parent["project_id"]
        now = self._now_iso()
        tid = new_id()
        with self.db.tx() as c:
            nxt = c.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM tasks").fetchone()[0]
            cols = {**clean, "id": tid, "parent_id": parent_id or None, "sort_order": nxt,
                    "created_at": now, "updated_at": now}
            c.execute(f"INSERT INTO tasks({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                      list(cols.values()))
            if parent_id:  # a new pending subtask reopens a completed parent
                self._reopen_row(c, parent_id)
            self._refresh_day(clean["planned_date"])
        return self.get(tid)

    def update(self, task_id, **patch) -> dict:
        bad = set(patch) - EDITABLE
        if bad:
            raise ValidationError(f"cannot edit fields: {sorted(bad)}")
        old = self._row(task_id)
        clean = self._clean(patch)
        if not clean:
            return self.get(task_id)
        if old["parent_id"]:  # subtasks always follow their parent's day/project
            clean.pop("planned_date", None)
            clean.pop("project_id", None)
        clean["updated_at"] = self._now_iso()
        with self.db.tx() as c:
            sets = ",".join(f"{k}=?" for k in clean)
            c.execute(f"UPDATE tasks SET {sets} WHERE id=?", [*clean.values(), task_id])
            cascade = {k: clean[k] for k in ("planned_date", "project_id") if k in clean}
            if cascade:
                s = ",".join(f"{k}=?" for k in cascade)
                c.execute(f"UPDATE tasks SET {s} WHERE parent_id=?", [*cascade.values(), task_id])
            self._refresh_day(old["planned_date"])
            if "planned_date" in clean:
                self._refresh_day(clean["planned_date"])
        return self.get(task_id)

    def move_to_date(self, task_id, date) -> dict:
        """Weekly planning / add project task to a day. date=None sends it to the backlog."""
        return self.update(task_id, planned_date=date)

    def complete(self, task_id) -> dict:
        t = self._row(task_id)
        now = self._now_iso()
        with self.db.tx() as c:
            if t["status"] != "done":
                c.execute("UPDATE tasks SET status='done', completed_at=?, updated_at=? "
                          "WHERE id=?", (now, now, task_id))
            c.execute("UPDATE tasks SET status='done', completed_at=?, updated_at=? "
                      "WHERE parent_id=? AND status='pending'", (now, now, task_id))
            self._refresh_day(t["planned_date"])
        out = self.get(task_id)
        if t["planned_date"]:
            out["day_complete"] = self.summary(t["planned_date"])["all_done"]
        return out

    def _reopen_row(self, c, task_id):
        c.execute("UPDATE tasks SET status='pending', completed_at=NULL, updated_at=? WHERE id=?",
                  (self._now_iso(), task_id))

    def reopen(self, task_id) -> dict:
        t = self._row(task_id)
        with self.db.tx() as c:
            self._reopen_row(c, task_id)
            if t["parent_id"]:
                self._reopen_row(c, t["parent_id"])
            self._refresh_day(t["planned_date"])
        return self.get(task_id)

    def delete(self, task_id) -> bool:
        t = self._row(task_id)
        with self.db.tx() as c:
            c.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            self._refresh_day(t["planned_date"])
        return True

    def reorder(self, ids: list) -> bool:
        with self.db.tx() as c:
            for i, tid in enumerate(ids):
                c.execute("UPDATE tasks SET sort_order=? WHERE id=?", (i + 1, tid))
        return True

    # ---- daily record bookkeeping ------------------------------------
    def _refresh_day(self, date):
        """Keep the live daily record (planned/completed/all_done_at) in sync."""
        if not date:
            return
        c = self.db.conn
        r = c.execute("SELECT COUNT(*) t, COALESCE(SUM(status='pending'),0) p FROM tasks "
                      "WHERE planned_date=? AND parent_id IS NULL", (date,)).fetchone()
        total, pending = r["t"], r["p"]
        row = c.execute("SELECT all_done_at, finalized FROM daily_records WHERE date=?",
                        (date,)).fetchone()
        if row and row["finalized"]:
            return
        done_at = row["all_done_at"] if row else None
        if total > 0 and pending == 0:
            done_at = done_at or self._now_iso()
        else:
            done_at = None
        if row or done_at or total:
            c.execute("INSERT INTO daily_records(date, planned, completed, all_done_at) "
                      "VALUES(?,?,?,?) ON CONFLICT(date) DO UPDATE SET planned=excluded.planned, "
                      "completed=excluded.completed, all_done_at=excluded.all_done_at",
                      (date, total, total - pending, done_at))
