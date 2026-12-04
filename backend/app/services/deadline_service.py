import calendar
import re
from datetime import date, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.services.reminder_service import workspace_timezone

DeadlineCertainty = Literal["explicit", "resolved", "ambiguous", "none"]

_MONTH_NUMBERS: dict[str, int] = {
    **{calendar.month_name[m].casefold(): m for m in range(1, 13)},
    **{calendar.month_abbr[m].casefold(): m for m in range(1, 13)},
    "sept": 9,
}
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_DMY_DATE_RE = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$")
_YEARLESS_DM_RE = re.compile(r"^(\d{1,2})[-/.](\d{1,2})$")
_TWO_DIGIT_YEAR_RE = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2})$")
_DAY_MONTH_YEAR_RE = re.compile(
    r"^(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]+),?\s+(\d{4})$"
)
_MONTH_DAY_YEAR_RE = re.compile(
    r"^([a-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})$"
)
_DAY_MONTH_YEARLESS_RE = re.compile(r"^(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]+)$")
_MONTH_DAY_YEARLESS_RE = re.compile(r"^([a-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?$")


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _parse_explicit_or_yearless_date(
    normalized: str,
    meeting_date: date | None,
) -> tuple[date | None, DeadlineCertainty] | None:
    if match := _ISO_DATE_RE.match(normalized):
        parsed = _safe_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        return (parsed, "explicit") if parsed else (None, "ambiguous")

    if match := _DMY_DATE_RE.match(normalized):
        # Day-first convention: dd-mm-yyyy, dd/mm/yyyy, dd.mm.yyyy
        parsed = _safe_date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
        return (parsed, "explicit") if parsed else (None, "ambiguous")

    if _TWO_DIGIT_YEAR_RE.match(normalized):
        return None, "ambiguous"

    if match := _DAY_MONTH_YEAR_RE.match(normalized):
        month = _MONTH_NUMBERS.get(match.group(2))
        if not month:
            return None
        parsed = _safe_date(int(match.group(3)), month, int(match.group(1)))
        return (parsed, "explicit") if parsed else (None, "ambiguous")

    if match := _MONTH_DAY_YEAR_RE.match(normalized):
        month = _MONTH_NUMBERS.get(match.group(1))
        if not month:
            return None
        parsed = _safe_date(int(match.group(3)), month, int(match.group(2)))
        return (parsed, "explicit") if parsed else (None, "ambiguous")

    if match := _YEARLESS_DM_RE.match(normalized):
        if meeting_date is None:
            return None, "ambiguous"
        parsed = _safe_date(meeting_date.year, int(match.group(2)), int(match.group(1)))
        return (parsed, "resolved") if parsed else (None, "ambiguous")

    if match := _DAY_MONTH_YEARLESS_RE.match(normalized):
        month = _MONTH_NUMBERS.get(match.group(2))
        if not month:
            return None
        if meeting_date is None:
            return None, "ambiguous"
        parsed = _safe_date(meeting_date.year, month, int(match.group(1)))
        return (parsed, "resolved") if parsed else (None, "ambiguous")

    if match := _MONTH_DAY_YEARLESS_RE.match(normalized):
        month = _MONTH_NUMBERS.get(match.group(1))
        if not month:
            return None
        if meeting_date is None:
            return None, "ambiguous"
        parsed = _safe_date(meeting_date.year, month, int(match.group(2)))
        return (parsed, "resolved") if parsed else (None, "ambiguous")

    return None


def resolve_relative_deadline(
    phrase: str | None,
    meeting_date: date | None,
    timezone_name: str | None = None,
) -> tuple[date | None, DeadlineCertainty]:
    if not phrase:
        return None, "none"

    resolved_timezone = timezone_name or workspace_timezone()
    try:
        ZoneInfo(resolved_timezone)
    except ZoneInfoNotFoundError:
        resolved_timezone = "UTC"

    normalized = re.sub(r"\s+", " ", phrase.strip().casefold())
    normalized = re.sub(r"^(?:due\s+on|by|before|due|on)\s+", "", normalized)
    normalized = normalized.rstrip(".,;")

    explicit_result = _parse_explicit_or_yearless_date(normalized, meeting_date)
    if explicit_result is not None:
        return explicit_result

    if meeting_date is None:
        return None, "ambiguous"

    if normalized == "tomorrow":
        return meeting_date + timedelta(days=1), "resolved"
    if normalized == "in two weeks":
        return meeting_date + timedelta(days=14), "resolved"
    if normalized in {"eod", "end of day", "close of day"}:
        return meeting_date, "resolved"
    if normalized in {"end of month", "month end", "month-end"}:
        return date(meeting_date.year, meeting_date.month, calendar.monthrange(meeting_date.year, meeting_date.month)[1]), "resolved"
    if normalized in {"end of week", "by end of week", "week end", "week-end"}:
        monday = meeting_date - timedelta(days=meeting_date.weekday())
        # Convention: end of week means Friday in the meeting's ISO week.
        return monday + timedelta(days=4), "resolved"

    weekdays = {
        "monday": 0,
        "tuesday": 1,
        "wednesday": 2,
        "thursday": 3,
        "friday": 4,
        "saturday": 5,
        "sunday": 6,
    }

    for name, target in weekdays.items():
        if normalized == f"next {name}":
            monday = meeting_date - timedelta(days=meeting_date.weekday())
            # "Next Friday" means Friday of the next ISO calendar week.
            return monday + timedelta(days=7 + target), "resolved"
        if normalized == f"this {name}":
            days_ahead = (target - meeting_date.weekday()) % 7
            return meeting_date + timedelta(days=days_ahead), "resolved"
        if normalized == name:
            if meeting_date.weekday() == target:
                # Same weekday has both today/soon and next-week readings.
                return None, "ambiguous"
            days_ahead = (target - meeting_date.weekday()) % 7
            return meeting_date + timedelta(days=days_ahead), "resolved"

    if any(marker in normalized for marker in ("soon", "later", "tbd", "after the ", "launch")):
        return None, "ambiguous"
    return None, "ambiguous"
