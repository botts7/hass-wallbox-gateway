"""Periodic battery-balance schedule — pure, testable.

LFP (and to a lesser extent NMC) packs benefit from a periodic full charge so
the BMS can rebalance cells and recalibrate its SOC estimate. Rather than
charge to 100% every night (bad for calendar ageing, and often needless), the
Charge Assistant charges only to the everyday floor on normal nights and lifts
that to a balance target (default 100%) once every N days.

This module owns just the "is a balance due, and when's the next one" decision
and the resulting night target. It is deliberately free of Home Assistant
imports so it can be unit-tested with plain ``date`` objects — the controller
passes in the local date, reads/writes the persisted last-balance date, and
does the actual charging.

Dates are local calendar dates (a balance "night" belongs to the date the
window opens). ``last_balance`` is the date the pack last reached the balance
target, or ``None`` if it never has under this config.
"""

from __future__ import annotations

from datetime import date, timedelta

# Sensible bounds so a typo in config can't disable balancing or hammer the
# pack. Weekly is the common LFP recommendation; fortnightly is the gentlest
# we offer.
MIN_INTERVAL_DAYS = 1
MAX_INTERVAL_DAYS = 90
DEFAULT_INTERVAL_DAYS = 7
DEFAULT_BALANCE_TARGET_PCT = 100.0


def _parse_date(value) -> date | None:
    """Accept a ``date``, a datetime, or an ISO 'YYYY-MM-DD' string → date."""
    if value is None or value == "":
        return None
    if isinstance(value, date):
        # datetime is a subclass of date; normalise to the date part.
        return date(value.year, value.month, value.day)
    try:
        y, m, d = str(value).strip()[:10].split("-")
        return date(int(y), int(m), int(d))
    except (ValueError, AttributeError):
        return None


def clamp_interval(days) -> int:
    """Coerce a configured interval to a sane int in [MIN, MAX]."""
    try:
        n = int(days)
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL_DAYS
    return max(MIN_INTERVAL_DAYS, min(n, MAX_INTERVAL_DAYS))


def is_balance_due(last_balance, today, interval_days) -> bool:
    """Is a balance charge due on/by ``today``?

    Due when the pack has never been balanced under this config, or when at
    least ``interval_days`` have elapsed since the last balance. A future
    ``last_balance`` (clock skew / manual edit) is treated as not due.
    """
    last = _parse_date(last_balance)
    day = _parse_date(today)
    if day is None:
        return False
    if last is None:
        return True
    if last > day:
        return False
    return (day - last).days >= clamp_interval(interval_days)


def next_balance_date(last_balance, today, interval_days) -> date:
    """The next calendar date a balance is due (today if already due/overdue)."""
    last = _parse_date(last_balance)
    day = _parse_date(today) or date(1970, 1, 1)
    if last is None or last > day:
        return day
    due = last + timedelta(days=clamp_interval(interval_days))
    return due if due > day else day


def night_target_pct(
    floor_pct: float,
    *,
    balance_enabled: bool,
    balance_due: bool,
    balance_target_pct: float = DEFAULT_BALANCE_TARGET_PCT,
) -> tuple[float, bool]:
    """The SOC target for tonight and whether it's a balance night.

    Normal nights target the everyday floor. When balancing is enabled and due,
    tonight targets ``balance_target_pct`` instead (never *below* the floor — a
    misconfigured low balance target still charges at least the floor).
    """
    if balance_enabled and balance_due:
        return max(float(floor_pct), float(balance_target_pct)), True
    return float(floor_pct), False


# ---------------------------------------------------------------------------
# How a balance runs (30 Nov 2026). Users pick what their car, tariff and
# solar can deliver:
#   mode "any"      (default, the original behaviour): a due night charges to
#                   the balance target from whatever level the car is at.
#   mode "from_low" a real balance as BYD describes it, about 30% to 100%: once
#                   due, it waits for a night the car is plugged in at or below
#                   the start level, then keeps the balance target until it's
#                   reached (a "cycle", up to CYCLE_MAX_DAYS), so the cheap
#                   window and then solar can finish it over more than one night.
#   finish "cheap"     charge only in the cheap window (and solar by day).
#   finish "overnight" start before the window if needed to reach the target by
#                   the window end (uses some dearer hours).
# A reminder is due when no balance has happened for twice the interval.
# ---------------------------------------------------------------------------

MODE_ANY = "any"
MODE_FROM_LOW = "from_low"
FINISH_CHEAP = "cheap"
FINISH_OVERNIGHT = "overnight"
DEFAULT_START_PCT = 30.0
CYCLE_MAX_DAYS = 3


def clamp_start_pct(value) -> float:
    """The start level for a from-low balance, 5 to 90 (default 30)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return DEFAULT_START_PCT
    return max(5.0, min(90.0, v))


def cycle_active(cycle, today) -> bool:
    """Is a from-low balance under way? Active from the day it started for
    CYCLE_MAX_DAYS days (the window, then solar, then more nights)."""
    if not isinstance(cycle, dict):
        return False
    started = _parse_date(cycle.get("started"))
    day = _parse_date(today)
    if started is None or day is None or started > day:
        return False
    return (day - started).days < CYCLE_MAX_DAYS


def should_start_cycle(*, due: bool, soc, start_pct, plugged) -> bool:
    """Start a from-low balance now? Due, plugged in, and at or below the
    start level."""
    if not due or plugged is not True or soc is None:
        return False
    try:
        return float(soc) <= clamp_start_pct(start_pct)
    except (TypeError, ValueError):
        return False


def reminder_due(last_balance, today, interval_days, last_reminded) -> bool:
    """No balance for twice the interval, and not reminded within the last
    interval."""
    last = _parse_date(last_balance)
    day = _parse_date(today)
    if last is None or day is None or last > day:
        return False
    n = clamp_interval(interval_days)
    if (day - last).days < 2 * n:
        return False
    told = _parse_date(last_reminded)
    return told is None or told > day or (day - told).days >= n
