"""Productivity analytics and the daily score.

Score design (0-100), per day, over top-level planned tasks:
  * each task weighs by priority (critical 4, high 3, medium 2, low 1);
  * "trivial" tasks (estimate < 10 min) are capped: together they may carry at
    most 25% of the non-trivial weight, so padding the list with quick wins
    cannot make up for undone real work;
  * a task finished after its deadline earns 70% of its weight;
  * score = earned weight / planned weight;
  * under-planning guard: if the day's planned weight is below half of the
    trailing 14-day average, the score is scaled down proportionally, so
    planning almost nothing does not give an easy 100.
"""
from datetime import date as Date, datetime, timedelta

from .common import PRIORITY_WEIGHT, norm_date

LATE_FACTOR = 0.7
TRIVIAL_MINUTES = 10
TRIVIAL_CAP = 0.25
BASELINE_DAYS = 14
MIN_BASELINE_SAMPLES = 3
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _parse(d):
    return datetime.strptime(d, "%Y-%m-%d").date()


class AnalyticsService:
    def __init__(self, db, tasks):
        self.db = db
        self.tasks = tasks

    @staticmethod
    def _trivial(t):
        return t["est_minutes"] is not None and t["est_minutes"] < TRIVIAL_MINUTES

    def _weights(self, rows):
        """Per-task weights after the trivial-task cap."""
        base = {t["id"]: PRIORITY_WEIGHT[t["priority"]] for t in rows}
        real = sum(base[t["id"]] for t in rows if not self._trivial(t))
        triv = sum(base[t["id"]] for t in rows if self._trivial(t))
        factor = 1.0
        if real > 0 and triv > TRIVIAL_CAP * real:
            factor = TRIVIAL_CAP * real / triv
        return {t["id"]: base[t["id"]] * (factor if self._trivial(t) else 1.0) for t in rows}

    def baseline(self, date):
        start = (_parse(date) - timedelta(days=BASELINE_DAYS)).isoformat()
        rows = self.db.conn.execute(
            "SELECT planned_weight FROM daily_records WHERE finalized=1 AND planned>0 "
            "AND date>=? AND date<?", (start, date)).fetchall()
        if len(rows) < MIN_BASELINE_SAMPLES:
            return None
        return sum(r[0] for r in rows) / len(rows)

    def compute_day(self, date) -> dict:
        rows = [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM tasks WHERE planned_date=? AND parent_id IS NULL", (date,))]
        planned_w = earned = 0.0
        completed = on_time = 0
        weights = self._weights(rows)
        for t in rows:
            w = weights[t["id"]]
            planned_w += w
            if t["status"] == "done":
                completed += 1
                late = bool(t["due_date"] and t["completed_at"] and t["completed_at"] > t["due_date"])
                if t["due_date"] and not late:
                    on_time += 1
                earned += w * (LATE_FACTOR if late else 1.0)
        score = 100.0 * earned / planned_w if planned_w else 0.0
        base = self.baseline(date)
        if base and planned_w < 0.5 * base:
            score *= planned_w / (0.5 * base)
        rec = self.db.conn.execute("SELECT all_done_at FROM daily_records WHERE date=?",
                                   (date,)).fetchone()
        return {
            "date": date, "planned": len(rows), "completed": completed,
            "unfinished": len(rows) - completed, "on_time": on_time,
            "planned_weight": round(planned_w, 2), "score": round(score, 1),
            "all_done_at": rec["all_done_at"] if rec else None, "finalized": False,
        }

    def finalize_day(self, date) -> dict:
        """Freeze a past day's numbers (called before unfinished tasks are carried)."""
        s = self.compute_day(date)
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO daily_records(date,planned,completed,unfinished,on_time,"
                "planned_weight,score,all_done_at,finalized) VALUES(?,?,?,?,?,?,?,?,1) "
                "ON CONFLICT(date) DO UPDATE SET planned=excluded.planned, "
                "completed=excluded.completed, unfinished=excluded.unfinished, "
                "on_time=excluded.on_time, planned_weight=excluded.planned_weight, "
                "score=excluded.score, all_done_at=excluded.all_done_at, finalized=1",
                (date, s["planned"], s["completed"], s["unfinished"], s["on_time"],
                 s["planned_weight"], s["score"], s["all_done_at"]))
        s["finalized"] = True
        return s

    def day_stats(self, date=None) -> dict:
        date = norm_date(date) or self.tasks.today()
        row = self.db.conn.execute(
            "SELECT * FROM daily_records WHERE date=? AND finalized=1", (date,)).fetchone()
        s = (dict(row) | {"finalized": True}) if row else self.compute_day(date)
        s["percent"] = round(100 * s["completed"] / s["planned"], 1) if s["planned"] else 0.0
        s["weekday"] = WEEKDAYS[_parse(date).weekday()]
        return s

    def days(self, start, end) -> list:
        d, e, out = _parse(norm_date(start)), _parse(norm_date(end)), []
        while d <= e:
            out.append(self.day_stats(d.isoformat()))
            d += timedelta(days=1)
        return out

    @staticmethod
    def _aggregate(days):
        active = [d for d in days if d["planned"] > 0]
        planned = sum(d["planned"] for d in active)
        completed = sum(d["completed"] for d in active)
        return {
            "days_active": len(active),
            "planned": planned, "completed": completed,
            "remaining": planned - completed,
            "completion_percent": round(100 * completed / planned, 1) if planned else 0.0,
            "avg_score": round(sum(d["score"] for d in active) / len(active), 1) if active else 0.0,
            "on_time": sum(d["on_time"] for d in active),
            "unfinished": sum(d["unfinished"] for d in active),
            # consistency: share of planned days where >= 80% of the plan was finished
            "consistency_percent": round(
                100 * sum(1 for d in active if d["percent"] >= 80) / len(active), 1) if active else 0.0,
            "best_day": max(active, key=lambda d: (d["score"], d["completed"]))["date"] if active else None,
        }

    def weekly_summary(self, week_start=None) -> dict:
        if week_start:
            start = _parse(norm_date(week_start))
        else:
            today = _parse(self.tasks.today())
            start = today - timedelta(days=today.weekday())
        days = self.days(start.isoformat(), (start + timedelta(days=6)).isoformat())
        return {"week_start": start.isoformat(), "days": days, **self._aggregate(days)}

    def monthly_summary(self, year, month) -> dict:
        first = Date(int(year), int(month), 1)
        nxt = Date(first.year + (first.month == 12), first.month % 12 + 1, 1)
        days = self.days(first.isoformat(), (nxt - timedelta(days=1)).isoformat())
        return {"year": first.year, "month": first.month, "days": days, **self._aggregate(days)}

    def weekday_stats(self, last_days=90) -> list:
        end = _parse(self.tasks.today())
        days = self.days((end - timedelta(days=last_days - 1)).isoformat(), end.isoformat())
        out = []
        for i, name in enumerate(WEEKDAYS):
            ds = [d for d in days if d["planned"] > 0 and _parse(d["date"]).weekday() == i]
            out.append({"weekday": name, "days": len(ds),
                        "avg_score": round(sum(d["score"] for d in ds) / len(ds), 1) if ds else 0.0})
        return sorted(out, key=lambda r: -r["avg_score"])

    def category_breakdown(self, start, end) -> list:
        s, e = norm_date(start), norm_date(end)
        rows = self.db.conn.execute(
            "SELECT category, SUM(status='done') completed, SUM(status='pending') pending "
            "FROM tasks WHERE parent_id IS NULL AND ("
            " (status='done' AND substr(completed_at,1,10) BETWEEN ? AND ?) OR"
            " (status='pending' AND planned_date BETWEEN ? AND ?)) "
            "GROUP BY category ORDER BY completed DESC", (s, e, s, e))
        return [dict(r) for r in rows]
