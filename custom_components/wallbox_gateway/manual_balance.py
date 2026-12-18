"""One-off battery balance on request ("Balance tonight" / "Balance now").

The car sometimes asks for a full charge (BYD's 100 % calibration prompt) out
of step with the periodic balance. A manual request makes the next night a
balance night whatever the periodic schedule says:

- "tonight": charges in the cheap window (the usual timing) and keeps going
  past the window end until it reaches the balance target.
- "now": starts straight away.

The request records a normal balance when it completes (so the periodic
interval restarts) and expires after MAX_DAYS if the car never got there
(unplugged, away). It is stored as {"mode": ..., "requested": "YYYY-MM-DD"}.

Pure, HA-free; charge_assistant.py does the I/O and the notifications.
"""

from __future__ import annotations

from datetime import date, timedelta

MODE_TONIGHT = "tonight"
MODE_NOW = "now"
MODES = (MODE_TONIGHT, MODE_NOW)
# A "tonight" request made in the evening must still cover that night's
# window, which ends the next morning, so it lives for today and tomorrow.
MAX_DAYS = 2


def _parse_date(v) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None


def make_request(mode: str, today) -> dict | None:
    """A new request, or None for an unknown mode."""
    day = _parse_date(today)
    if mode not in MODES or day is None:
        return None
    return {"mode": mode, "requested": day.isoformat()}


def is_active(req, today) -> bool:
    """Is the request still live today (from the day it was made, MAX_DAYS)?"""
    if not isinstance(req, dict) or req.get("mode") not in MODES:
        return False
    made = _parse_date(req.get("requested"))
    day = _parse_date(today)
    if made is None or day is None or made > day:
        return False
    return day < made + timedelta(days=MAX_DAYS)


def is_now(req) -> bool:
    return isinstance(req, dict) and req.get("mode") == MODE_NOW


def plan_message(*, mode: str, soc: float | None, target: float,
                 kwh: float | None, hours: float | None,
                 start: str | None, finish: str | None,
                 window_end: str | None, plugged: bool | None) -> str:
    """The note sent when the user asks for a balance: what will happen and
    roughly when. Times are local "HH:MM" strings, any of which may be None
    when the assistant has no energy model or no window."""
    tgt = f"{target:.0f}%"
    if soc is not None and kwh is not None and hours is not None:
        span = f"from {soc:.0f}% to {tgt} (about {kwh:.0f} kWh, {hours:.1f} h)"
    else:
        span = f"to {tgt}"
    if mode == MODE_NOW:
        msg = f"Battery balance started now: charging {span}"
        msg += f", done around {finish}." if finish else "."
    else:
        msg = f"Battery balance tonight: charging {span}"
        if start:
            msg += f". It starts around {start} in your cheap window"
            msg += f" and should finish about {finish}" if finish else ""
        msg += "."
        if window_end:
            msg += (f" If it isn't done by {window_end} it keeps going until it "
                    f"reaches {tgt}.")
        else:
            msg += f" It keeps going until it reaches {tgt}."
    if plugged is False:
        msg += " Plug the car in" + (" to start." if mode == MODE_NOW else " before then.")
    return msg


def reconcile(stored_last: str | None, mine_last: str | None,
              mine_req: dict | None) -> tuple[str | None, dict | None]:
    """Merge our in-memory (last_balance, request) with what the Store already
    holds before saving, so a stale writer can never move the record backwards.

    10 Dec 2026: a balance completed (last_balance 9 Dec, request cleared), then
    an older Charge Assistant copy from an earlier reload saved its own state
    (last_balance 14 Nov, request still set) over it, and the next night ran a
    second full balance. Rules: last_balance only ever moves forward, and a
    request made on or before the latest balance is already done.
    """
    a, b = _parse_date(stored_last), _parse_date(mine_last)
    last = mine_last
    if a is not None and (b is None or a > b):
        last = stored_last
    req = mine_req
    made = _parse_date(req.get("requested")) if isinstance(req, dict) else None
    done = _parse_date(last)
    if made is not None and done is not None and made <= done:
        req = None
    return last, req


def done_message(target: float, interval_days: int | None) -> str:
    msg = f"Battery balanced: the car reached {target:.0f}%."
    if interval_days:
        msg += f" Next periodic balance in {interval_days} days."
    return msg
