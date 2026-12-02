"""Application facade: wires services together and exposes a JSON-friendly RPC surface."""
import json
import logging
import os
from datetime import datetime

from . import backup
from .analytics import AnalyticsService
from .common import CATEGORIES, PRIORITY_WEIGHT, HudError
from .db import SCHEMA_VERSION, default_db_path, open_database
from .projects import ProjectService
from .rollover import RolloverService
from .settings import SettingsService
from . import __version__

log = logging.getLogger("hud.app")


class HudApp:
    def __init__(self, db_path=None, backup_dir=None, now=datetime.now):
        db_path = db_path or default_db_path()
        if backup_dir is None and db_path != ":memory:":
            backup_dir = os.path.join(os.path.dirname(os.path.abspath(db_path)), "backups")
        self.backup_dir, self.now = backup_dir, now
        self.db = open_database(db_path, backup_dir)
        self.settings = SettingsService(self.db)
        from .tasks import TaskService
        self.tasks = TaskService(self.db, self.settings, now)
        self.projects = ProjectService(self.db, now)
        self.analytics = AnalyticsService(self.db, self.tasks)
        self.rollover = RolloverService(self.db, self.tasks, self.analytics, self.settings)
        t, p, a, r = self.tasks, self.projects, self.analytics, self.rollover
        self.methods = {
            # tasks
            "add_task": lambda x: t.add(**x),
            "get_task": lambda x: t.get(x["id"]),
            "update_task": lambda x: t.update(x["id"], **x.get("patch", {})),
            "complete_task": lambda x: t.complete(x["id"]),
            "reopen_task": lambda x: t.reopen(x["id"]),
            "delete_task": lambda x: t.delete(x["id"]),
            "move_task": lambda x: t.move_to_date(x["id"], x.get("date")),
            "reorder_tasks": lambda x: t.reorder(x["ids"]),
            "list_tasks": lambda x: t.list(**x),
            "summary": lambda x: t.summary(x.get("date")),
            "hud_state": lambda x: self.hud_state(),
            # rollover
            "rollover": lambda x: r.run(),
            "stale_tasks": lambda x: r.stale(),
            "carry_forward": lambda x: r.carry_forward(x["ids"], x.get("to_date")),
            "defer_tasks": lambda x: r.defer(x["ids"]),
            # projects
            "list_projects": lambda x: p.list(x.get("status")),
            "get_project": lambda x: p.get(x["id"]),
            "add_project": lambda x: p.add(**x),
            "update_project": lambda x: p.update(x["id"], **x.get("patch", {})),
            "delete_project": lambda x: p.delete(x["id"]),
            # analytics
            "day_stats": lambda x: a.day_stats(x.get("date")),
            "weekly_summary": lambda x: a.weekly_summary(x.get("week_start")),
            "monthly_summary": lambda x: a.monthly_summary(x["year"], x["month"]),
            "weekday_stats": lambda x: a.weekday_stats(x.get("last_days", 90)),
            "category_breakdown": lambda x: a.category_breakdown(x["start"], x["end"]),
            # settings / backup / meta
            "get_settings": lambda x: self.settings.get_all(),
            "set_setting": lambda x: self.settings.set(x["key"], x["value"]),
            "export_backup": lambda x: backup.export_json(self.db, now),
            "import_backup": lambda x: self._import(x["data"]),
            "snapshot": lambda x: self._snapshot(),
            "meta": lambda x: {"version": __version__, "schema": SCHEMA_VERSION,
                               "today": t.today(), "categories": CATEGORIES,
                               "priorities": list(PRIORITY_WEIGHT)},
        }
        self.read_only = {"get_task", "list_tasks", "summary", "stale_tasks", "list_projects",
                          "get_project", "hud_state", "day_stats", "weekly_summary", "monthly_summary",
                          "weekday_stats", "category_breakdown", "get_settings",
                          "export_backup", "meta"}

    def hud_state(self) -> dict:
        """Everything the widget/overlay need, in one atomic read."""
        today = self.tasks.today()
        stale = [{k: x[k] for k in ("id", "title", "priority", "planned_date", "carry_count")}
                 for x in self.rollover.stale()]
        return {"today": today, "summary": self.tasks.summary(today),
                "tasks": self.tasks.list(planned_date=today), "stale": stale,
                "settings": self.settings.get_all()}

    def _snapshot(self):
        if not self.backup_dir:
            return None
        return backup.snapshot(self.db, self.backup_dir, now=self.now)

    def _import(self, data):
        if self.backup_dir:  # safety copy of current state before replacing it
            backup.snapshot(self.db, self.backup_dir, now=self.now)
        return backup.import_json(self.db, data)

    def startup(self) -> dict:
        info = self.rollover.run()
        if self.backup_dir:
            try:
                backup.snapshot_daily(self.db, self.backup_dir, now=self.now)
            except Exception:
                log.exception("daily snapshot failed")
        return info

    def dispatch(self, name: str, args_json: str = "{}"):
        """Returns (json_reply, mutated). Never raises."""
        fn = self.methods.get(name)
        if fn is None:
            return json.dumps({"ok": False, "code": "unknown_method",
                               "error": f"unknown method {name!r}"}), False
        try:
            args = json.loads(args_json) if args_json else {}
            if not isinstance(args, dict):
                raise TypeError("arguments must be a JSON object")
            result = fn(args)
            return json.dumps({"ok": True, "result": result}), name not in self.read_only
        except HudError as e:
            return json.dumps({"ok": False, "code": e.code, "error": str(e)}), False
        except (TypeError, KeyError, json.JSONDecodeError) as e:
            log.warning("bad arguments for %s: %r", name, e)
            return json.dumps({"ok": False, "code": "bad_args", "error": f"bad arguments: {e}"}), False
        except Exception as e:
            log.exception("internal error in %s", name)
            return json.dumps({"ok": False, "code": "internal", "error": str(e)}), False

    def close(self):
        self.db.close()
