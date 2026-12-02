"""Persistent application settings (JSON values in the settings table)."""
import copy
import json

from .common import ValidationError, norm_time

DEFAULTS = {
    "theme": "dark",
    "opacity": 0.92,
    "font_size": 13,
    "widget_position": None,
    "widget_size": None,
    "widget_mode": "compact",
    "widget_visible": True,
    "show_credit": True,            # "Made by CodeDhairya100" line at the bottom of the widget
    "click_through": False,
    "startup_enabled": True,
    "auto_carry_forward": False,
    "daily_reset_time": "00:00",
    "history_retention_days": 0,    # opt-in: completed history older than this is deleted; 0 = keep forever
    "overlay": {
        "enabled": True, "orientation": "vertical", "position": "bottom-right",
        "max_tasks": 5, "opacity": 0.8, "font_size": 13, "spacing": 6,
        "completed_style": "fade", "monitor": "primary", "auto_collapse": True,
    },
    "notifications": {
        "enabled": True, "sound": False, "reminder_lead_minutes": [30, 10],
        "overdue_repeat_minutes": 60, "end_of_day_time": "18:00",
        "inactivity_minutes": 0, "completion": True,
    },
    "focus": {"work_minutes": 25, "break_minutes": 5,
              "long_break_minutes": 15, "sessions_before_long": 4},
}

ENUMS = {"theme": {"dark", "light"}}


class SettingsService:
    def __init__(self, db):
        self.db = db

    def _stored(self, key):
        row = self.db.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else None

    def get(self, key):
        if key not in DEFAULTS:
            raise ValidationError(f"unknown setting {key!r}")
        default = copy.deepcopy(DEFAULTS[key])
        stored = self._stored(key)
        if stored is None:
            return default
        if isinstance(default, dict) and isinstance(stored, dict):
            default.update(stored)
            return default
        return stored

    def get_all(self):
        return {k: self.get(k) for k in DEFAULTS}

    def set(self, key, value):
        if key not in DEFAULTS:
            raise ValidationError(f"unknown setting {key!r}")
        default = DEFAULTS[key]
        if isinstance(default, dict):
            if not isinstance(value, dict) or not set(value) <= set(default):
                raise ValidationError(f"{key} must be an object with keys {sorted(default)}")
            merged = self.get(key)
            merged.update(value)
            for sub, subval in merged.items():
                self._check_type(f"{key}.{sub}", default[sub], subval)
            value = merged
        else:
            self._check_type(key, default, value)
        if key in ENUMS and value not in ENUMS[key]:
            raise ValidationError(f"{key} must be one of {sorted(ENUMS[key])}")
        if key == "daily_reset_time":
            value = norm_time(value) or "00:00"
        if key == "history_retention_days" and not 0 <= value <= 3650:
            raise ValidationError("history_retention_days must be 0 (forever) to 3650")
        if key == "opacity" and not 0.1 <= value <= 1.0:
            raise ValidationError("opacity must be between 0.1 and 1.0")
        with self.db.tx() as c:
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, json.dumps(value)))
        return value

    @staticmethod
    def _check_type(name, default, value):
        if default is None or value is None:
            return  # nullable settings (e.g. widget_position)
        if isinstance(default, bool):
            ok = isinstance(value, bool)
        elif isinstance(default, (int, float)):
            ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        else:
            ok = isinstance(value, type(default))
        if not ok:
            raise ValidationError(f"{name} has wrong type")
