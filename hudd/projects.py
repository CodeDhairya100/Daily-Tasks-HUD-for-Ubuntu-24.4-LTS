"""Long-term projects with their own task pools."""
from datetime import datetime

from .common import (PRIORITY_WEIGHT, PROJECT_STATUSES, NotFound, ValidationError, iso,
                     new_id, norm_date)


class ProjectService:
    def __init__(self, db, now=datetime.now):
        self.db = db
        self.now = now

    def _clean(self, f):
        out = {}
        if "name" in f:
            name = (f["name"] or "").strip()
            if not name:
                raise ValidationError("project name is required")
            out["name"] = name
        if "description" in f:
            out["description"] = (f["description"] or "").strip()
        if "deadline" in f:
            out["deadline"] = norm_date(f["deadline"])
        if "priority" in f:
            if f["priority"] not in PRIORITY_WEIGHT:
                raise ValidationError(f"priority must be one of {sorted(PRIORITY_WEIGHT)}")
            out["priority"] = f["priority"]
        if "status" in f:
            if f["status"] not in PROJECT_STATUSES:
                raise ValidationError(f"status must be one of {PROJECT_STATUSES}")
            out["status"] = f["status"]
        return out

    def _with_progress(self, row):
        p = dict(row)
        r = self.db.conn.execute(
            "SELECT COUNT(*) t, COALESCE(SUM(status='done'),0) d FROM tasks "
            "WHERE project_id=? AND parent_id IS NULL", (p["id"],)).fetchone()
        p["tasks_total"], p["tasks_done"] = r["t"], r["d"]
        p["percent"] = round(100 * r["d"] / r["t"], 1) if r["t"] else 0.0
        return p

    def get(self, project_id):
        row = self.db.conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if not row:
            raise NotFound(f"project {project_id} not found")
        return self._with_progress(row)

    def list(self, status=None):
        sql, args = "SELECT * FROM projects", []
        if status:
            sql += " WHERE status=?"; args.append(status)
        rows = self.db.conn.execute(sql + " ORDER BY created_at", args)
        return [self._with_progress(r) for r in rows]

    def add(self, name, **fields):
        clean = self._clean({**fields, "name": name})
        pid = new_id()
        cols = {**clean, "id": pid, "created_at": iso(self.now())}
        with self.db.tx() as c:
            c.execute(f"INSERT INTO projects({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                      list(cols.values()))
        return self.get(pid)

    def update(self, project_id, **patch):
        self.get(project_id)
        clean = self._clean(patch)
        if clean:
            with self.db.tx() as c:
                c.execute(f"UPDATE projects SET {','.join(f'{k}=?' for k in clean)} WHERE id=?",
                          [*clean.values(), project_id])
        return self.get(project_id)

    def delete(self, project_id):
        """Deleting a project keeps its tasks (they become unassigned)."""
        self.get(project_id)
        with self.db.tx() as c:
            c.execute("DELETE FROM projects WHERE id=?", (project_id,))
        return True
