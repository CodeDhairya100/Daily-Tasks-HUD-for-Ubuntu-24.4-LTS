"""Daily rollover and carry-forward. Unfinished tasks are never deleted:
they stay pending until you approve carrying them or defer them to the backlog."""
import logging
from datetime import datetime, timedelta

from .common import ValidationError, iso, norm_date

log = logging.getLogger("hud.rollover")


class RolloverService:
    def __init__(self, db, tasks, analytics, settings):
        self.db, self.tasks, self.analytics, self.settings = db, tasks, analytics, settings

    def stale(self, today=None) -> list:
        """Pending top-level tasks still planned for a day before today."""
        today = norm_date(today) or self.tasks.today()
        rows = self.db.conn.execute(
            "SELECT id FROM tasks WHERE status='pending' AND parent_id IS NULL "
            "AND planned_date IS NOT NULL AND planned_date<? "
            "ORDER BY planned_date, sort_order", (today,)).fetchall()
        return [self.tasks.get(r["id"]) for r in rows]

    def run(self) -> dict:
        """Idempotent. Safe to call at startup, after resume and at the reset time."""
        today = self.tasks.today()
        with self.db.tx():
            dates = [r[0] for r in self.db.conn.execute(
                "SELECT DISTINCT planned_date FROM tasks WHERE parent_id IS NULL "
                "AND planned_date<? AND planned_date NOT IN "
                "(SELECT date FROM daily_records WHERE finalized=1) ORDER BY 1", (today,))]
            for d in dates:
                self.analytics.finalize_day(d)
            stale = self.stale(today)
            auto = 0
            if stale and self.settings.get("auto_carry_forward"):
                auto = self.carry_forward([t["id"] for t in stale])
        remaining = len(stale) - auto
        pruned = self.prune()
        if dates or stale:
            log.info("rollover: finalized=%s stale=%d auto_carried=%d", dates, len(stale), auto)
        return {"today": today, "finalized_days": dates,
                "needs_review": remaining, "auto_carried": auto, "pruned": pruned}

    def prune(self) -> dict:
        """Delete completed history older than the retention window.

        Never touches pending tasks. Completed tasks that belong to a project are
        kept so project progress stays accurate (they go when the project is deleted)."""
        days = self.settings.get("history_retention_days")
        if not days:
            return {"tasks": 0, "days": 0, "focus_sessions": 0}
        cutoff_d = (datetime.strptime(self.tasks.today(), "%Y-%m-%d")
                    - timedelta(days=days)).date().isoformat()
        with self.db.tx() as c:
            t = c.execute(
                "DELETE FROM tasks WHERE status='done' AND parent_id IS NULL "
                "AND project_id IS NULL AND completed_at IS NOT NULL "
                "AND substr(completed_at,1,10)<?", (cutoff_d,)).rowcount
            d = c.execute("DELETE FROM daily_records WHERE finalized=1 AND date<?",
                          (cutoff_d,)).rowcount
            f = c.execute("DELETE FROM focus_sessions WHERE substr(start_time,1,10)<?",
                          (cutoff_d,)).rowcount
            c.execute("DELETE FROM reminders WHERE fired=1 AND substr(fire_at,1,10)<?",
                      (cutoff_d,))
        if t or d or f:
            log.info("pruned history older than %s: %d tasks, %d days, %d focus sessions",
                     cutoff_d, t, d, f)
        return {"tasks": t, "days": d, "focus_sessions": f}

    def _move(self, ids, new_date, count_carry):
        if not isinstance(ids, list):
            raise ValidationError("ids must be a list")
        moved = 0
        now = iso(self.tasks.now())
        with self.db.tx() as c:
            for tid in ids:
                t = self.tasks._row(tid)
                if t["parent_id"] or t["status"] != "pending":
                    continue
                old = t["planned_date"]
                carry = ", carried_from=COALESCE(carried_from, planned_date), " \
                        "carry_count=carry_count+1" if count_carry else ""
                c.execute(f"UPDATE tasks SET planned_date=?, updated_at=?{carry} WHERE id=?",
                          (new_date, now, tid))
                c.execute("UPDATE tasks SET planned_date=?, updated_at=? WHERE parent_id=?",
                          (new_date, now, tid))
                self.tasks._refresh_day(old)
                moved += 1
            self.tasks._refresh_day(new_date)
        return moved

    def carry_forward(self, ids, to_date=None) -> int:
        """Approve carrying tasks to today (or an explicit date)."""
        return self._move(ids, norm_date(to_date) or self.tasks.today(), True)

    def defer(self, ids) -> int:
        """Decline carry-forward: tasks go to the backlog, not deleted."""
        return self._move(ids, None, False)
