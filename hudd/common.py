"""Shared constants, validation helpers and exceptions."""
import uuid
from datetime import datetime

PRIORITY_WEIGHT = {"critical": 4, "high": 3, "medium": 2, "low": 1}
CATEGORIES = {
    "coding": "Coding / DSA",
    "projects": "Development Projects",
    "college": "College / Academics",
    "personal": "Personal Work",
    "fitness": "Fitness",
    "learning": "Learning / Research",
    "misc": "Miscellaneous",
}
PROJECT_STATUSES = ("active", "paused", "completed", "archived")


class HudError(Exception):
    code = "error"


class ValidationError(HudError, ValueError):
    code = "validation"


class NotFound(HudError, LookupError):
    code = "not_found"


def new_id() -> str:
    return uuid.uuid4().hex


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _blank(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


def norm_date(v):
    """'YYYY-MM-DD' or None."""
    if _blank(v):
        return None
    try:
        return datetime.strptime(str(v).strip(), "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise ValidationError(f"invalid date {v!r}, expected YYYY-MM-DD")


def norm_due(v):
    """Deadline. Date-only values mean end of that day."""
    if _blank(v):
        return None
    s = str(v).strip()
    if len(s) == 10:
        return norm_date(s) + "T23:59:59"
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return iso(datetime.strptime(s, fmt))
        except ValueError:
            pass
    raise ValidationError(f"invalid deadline {v!r}")


def norm_time(v):
    """'HH:MM' or None."""
    if _blank(v):
        return None
    try:
        return datetime.strptime(str(v).strip(), "%H:%M").strftime("%H:%M")
    except ValueError:
        raise ValidationError(f"invalid time {v!r}, expected HH:MM")


def norm_int(v, lo, hi, name):
    if _blank(v):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValidationError(f"{name} must be an integer")
    if not lo <= n <= hi:
        raise ValidationError(f"{name} must be between {lo} and {hi}")
    return n
