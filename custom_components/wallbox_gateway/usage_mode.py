"""Car use: tell the assistant how the car is being used right now.

The learners (daily use, home pattern) adapt on their own, but over one to two
weeks, and the commute reserve never moves without a settings change. When the
user already knows their routine has changed (leave, working from home, a
holiday) they pick a mode instead:

- "normal": everything as configured.
- "home":   the car is home a lot more. The commute reserve drops to the home
            reserve (never raised by it), and the solar plan counts the car as
            home in daylight, without waiting for the learned pattern to catch
            up. Night charges then only cover what the sun won't.
- "away":   the car is away or parked up. No grid charging to a target, no
            battery balance, and the plug-in / balance reminders stay quiet.

An optional "until" date returns to normal automatically at END_HOUR (3 pm)
on that day: before the evening plan and the night charge, so the night going
into the next day (back at work, back home) is charged as normal, and the
"back to normal" note arrives at a sensible hour, not at midnight. Stored as
{"mode": ..., "until": "YYYY-MM-DD" | None}.

Pure, HA-free; charge_assistant.py does the I/O and the notifications.
"""

from __future__ import annotations

from datetime import date, datetime, time

MODE_NORMAL = "normal"
MODE_HOME = "home"
MODE_AWAY = "away"
MODES = (MODE_NORMAL, MODE_HOME, MODE_AWAY)

DEFAULT_HOME_RESERVE_PCT = 30
MIN_HOME_RESERVE_PCT = 10
MAX_HOME_RESERVE_PCT = 90
END_HOUR = 15   # local hour on the "until" day when it goes back to normal

# Notification kinds that "away" keeps quiet. Plans, charge results and
# warnings still go out: a charge that does happen must still be reported.
AWAY_QUIET_KINDS = ("reminder", "balance-reminder")


def _parse_date(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None


def make_state(mode: str, until=None, today=None) -> dict | None:
    """A new stored state, or None for an unknown mode or a past "until".
    "normal" never carries an end date."""
    if mode not in MODES:
        return None
    if mode == MODE_NORMAL or until in (None, ""):
        return {"mode": mode, "until": None}
    end = _parse_date(until)
    if end is None:
        return None
    state = {"mode": mode, "until": end.isoformat()}
    if today is not None and expired(state, today):
        return None   # already over (a past day, or today after END_HOUR)
    return state


def _as_moment(now) -> datetime | None:
    """A local naive datetime; a bare date counts as the start of that day."""
    if isinstance(now, datetime):
        return now.replace(tzinfo=None)
    if isinstance(now, date):
        return datetime.combine(now, time())
    d = _parse_date(now)
    return datetime.combine(d, time()) if d else None


def current(state, today) -> str:
    """The mode in force now ("normal" for junk or an expired state). ``today``
    is the local datetime (or a date, read as its start)."""
    if not isinstance(state, dict) or state.get("mode") not in MODES:
        return MODE_NORMAL
    if expired(state, today):
        return MODE_NORMAL
    return state["mode"]


def expired(state, today) -> bool:
    """Has a non-normal state reached END_HOUR on its "until" day?"""
    if not isinstance(state, dict) or state.get("mode") in (None, MODE_NORMAL):
        return False
    end = _parse_date(state.get("until"))
    now = _as_moment(today)
    if end is None or now is None:
        return False
    return now >= datetime.combine(end, time(END_HOUR))


def home_reserve(value) -> float:
    """The home reserve %, clamped; the default for junk."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return float(DEFAULT_HOME_RESERVE_PCT)
    return max(float(MIN_HOME_RESERVE_PCT), min(float(MAX_HOME_RESERVE_PCT), v))


def reserve_for(mode: str, reserve: float, home_reserve_pct) -> float:
    """The commute reserve to use: lowered to the home reserve in "home", never
    raised (a user whose reserve is already low keeps it)."""
    if mode == MODE_HOME:
        return min(reserve, home_reserve(home_reserve_pct))
    return reserve


def away_target(base: float, soc) -> float:
    """In "away" the target is where the car already is (no deficit, so no grid
    charge to a target). Unknown SOC keeps the base: never guess upward, and
    the floor / critical guards still protect a car that is genuinely low."""
    if soc is None:
        return base
    return min(base, float(soc))


def quiet(mode: str, kind: str) -> bool:
    """Should a notification of this kind stay quiet in this mode?"""
    return mode == MODE_AWAY and kind in AWAY_QUIET_KINDS


def label(state, today) -> str:
    """Short text for notifications: "Home more until 5 Jan, 3 pm", "Normal"."""
    mode = current(state, today)
    name = {MODE_NORMAL: "Normal", MODE_HOME: "Home more", MODE_AWAY: "Away"}[mode]
    end = _parse_date(state.get("until")) if isinstance(state, dict) else None
    if mode != MODE_NORMAL and end is not None:
        return f"{name} until {end.day} {end.strftime('%b')}, 3 pm"
    return name
