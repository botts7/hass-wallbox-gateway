"""Unit tests for the one-off battery balance request. HA-free.
Run:  py tests/test_manual_balance.py
"""

import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "custom_components", "wallbox_gateway"))
import manual_balance as M  # noqa: E402

CASES = []
def case(fn):
    CASES.append(fn); return fn


@case
def test_make_request():
    assert M.make_request("tonight", date(2026, 12, 8)) == {"mode": "tonight", "requested": "2026-12-08"}
    assert M.make_request("now", "2026-12-08") == {"mode": "now", "requested": "2026-12-08"}
    assert M.make_request("later", date(2026, 12, 8)) is None
    assert M.make_request("now", "junk") is None


@case
def test_active_today_and_tomorrow_then_expires():
    req = M.make_request("tonight", date(2026, 12, 8))
    assert M.is_active(req, date(2026, 12, 8))
    assert M.is_active(req, date(2026, 12, 9))      # the window runs past midnight
    assert not M.is_active(req, date(2026, 12, 10))
    assert not M.is_active(req, date(2026, 12, 7))  # clock went backwards


@case
def test_inactive_on_junk():
    for bad in (None, {}, {"mode": "x", "requested": "2026-12-08"}, {"mode": "now"}, "now"):
        assert not M.is_active(bad, date(2026, 12, 8)), bad


@case
def test_is_now():
    assert M.is_now({"mode": "now"})
    assert not M.is_now({"mode": "tonight"})
    assert not M.is_now(None)


@case
def test_tonight_message_full():
    msg = M.plan_message(mode="tonight", soc=57, target=100, kwh=35.5, hours=5.1,
                         start="00:05", finish="05:15", window_end="06:00", plugged=True)
    assert "from 57% to 100%" in msg and "36 kWh" in msg and "5.1 h" in msg
    assert "starts around 00:05" in msg and "finish about 05:15" in msg
    assert "If it isn't done by 06:00 it keeps going until it reaches 100%." in msg
    assert "Plug" not in msg


@case
def test_tonight_message_unplugged_no_model():
    msg = M.plan_message(mode="tonight", soc=None, target=100, kwh=None, hours=None,
                         start=None, finish=None, window_end=None, plugged=False)
    assert msg.startswith("Battery balance tonight: charging to 100%.")
    assert "keeps going until it reaches 100%" in msg
    assert msg.endswith("Plug the car in before then.")


@case
def test_now_message():
    msg = M.plan_message(mode="now", soc=57, target=100, kwh=35.5, hours=5.1,
                         start=None, finish="23:40", window_end="06:00", plugged=True)
    assert msg == ("Battery balance started now: charging from 57% to 100% "
                   "(about 36 kWh, 5.1 h), done around 23:40.")
    assert M.plan_message(mode="now", soc=None, target=100, kwh=None, hours=None, start=None,
                          finish=None, window_end=None, plugged=False).endswith("Plug the car in to start.")


@case
def test_reconcile_never_rolls_back():
    # 10 Dec 2026: done on the 9th, then a stale copy tried to save 14 Nov +
    # the old request. The newer stored balance wins and the request is done.
    req = {"mode": "tonight", "requested": "2026-12-08"}
    assert M.reconcile("2026-12-09", "2026-11-14", req) == ("2026-12-09", None)
    # Our own newer balance wins over an older stored one.
    assert M.reconcile("2026-11-14", "2026-12-09", None) == ("2026-12-09", None)
    # A request made after the last balance stays live.
    new = {"mode": "now", "requested": "2026-12-10"}
    assert M.reconcile("2026-12-09", "2026-12-09", new) == ("2026-12-09", new)
    # Nothing stored yet / no balance ever: keep ours.
    assert M.reconcile(None, None, new) == (None, new)
    assert M.reconcile(None, "junk", new) == ("junk", new)


@case
def test_done_message():
    assert M.done_message(100, 12) == "Battery balanced: the car reached 100%. Next periodic balance in 12 days."
    assert M.done_message(100, None) == "Battery balanced: the car reached 100%."


def main():
    for fn in CASES:
        fn(); print(f"  ok  {fn.__name__}")
    print(f"\n{len(CASES)}/{len(CASES)} passed")


if __name__ == "__main__":
    main()
