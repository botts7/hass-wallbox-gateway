"""Controller-glue tests — the decision logic that wires the pure helpers to
Home Assistant reads. Uses a minimal fake hass/coordinator (no
pytest-homeassistant dependency). HA must be importable (it is, in this env).

Covers this session's new glue: effective target (battery care), price-cap
gating, and surplus-source derivation feeding the controller. Run:
  py tests/test_controller_decisions.py
"""

import os
import sys
from datetime import timedelta

# Import the integration as a package (custom_components on path) so the
# package's relative imports resolve and stdlib `select` isn't shadowed.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "custom_components"))

try:
    import wallbox_gateway.charge_assistant as ca_mod
    from wallbox_gateway import const as C
    from homeassistant.util import dt as dt_util
    _HA_OK = True
except Exception as e:  # pragma: no cover - environment without HA
    print(f"--- test_controller_decisions: SKIPPED (HA not importable: {e})")
    _HA_OK = False

CASES = []
def case(fn):
    CASES.append(fn); return fn


class FakeState:
    def __init__(self, state, attrs=None):
        self.state = state
        self.attributes = attrs or {}


class FakeStates:
    def __init__(self, mapping):
        self._m = mapping
    def get(self, eid):
        return self._m.get(eid)


class FakeCoord:
    def __init__(self, raw_status=None, meter=None):
        self.data = {"raw_status": raw_status or {"control_owner": "integration"},
                     "meter": meter or {}}
        self.client = None


class FakeHass:
    def __init__(self, states, coord):
        self.states = FakeStates(states)
        self.data = {C.DOMAIN: {"e1": coord}}
    def async_create_task(self, coro):
        try:
            coro.close()      # we assert on _set_charging, not the BLE coro
        except Exception:
            pass


class FakeEntry:
    def __init__(self, opts):
        self.entry_id = "e1"
        self.data = {}
        self.options = {C.CA_KEY: opts}


def build(opts, states):
    coord = FakeCoord()
    hass = FakeHass(states, coord)
    ca = ca_mod.ChargeAssistant(hass, FakeEntry(opts))
    ca._opts = dict(opts)
    ca._charge_switch = None
    ca._charging_sensor = None
    ca._plugged_in = lambda: True
    calls = []
    ca._set_charging = lambda on: calls.append(on)
    return ca, calls


# ── effective target (battery care) ─────────────────────────────────
@case
def test_target_pct_daily_vs_trip():
    until_future = (dt_util.utcnow() + timedelta(hours=6)).isoformat()
    until_past = (dt_util.utcnow() - timedelta(hours=1)).isoformat()
    ca, _ = build({C.CA_TARGET_PCT: 80, C.CA_TRIP_TARGET: 100,
                   C.CA_TRIP_UNTIL: until_future}, {})
    assert ca._target_pct() == 100.0
    ca._opts[C.CA_TRIP_UNTIL] = until_past
    assert ca._target_pct() == 80.0


# ── effective-target sensor snapshot (target_status, #130 1a) ────────
@case
def test_target_status_fixed_source():
    ca, _ = build({C.CA_MODE: C.MODE_TARGET, C.CA_TARGET_PCT: 80}, {})
    st = ca.target_status()
    assert st is not None, "target mode must expose a target"
    assert st["target_pct"] == 80.0
    assert st["source"] == "fixed"
    assert st["active_car"] is None       # single-car → identity not meaningful
    assert st["departure"] is None


@case
def test_target_status_trip_source():
    until_future = (dt_util.utcnow() + timedelta(hours=6)).isoformat()
    ca, _ = build({C.CA_MODE: C.MODE_TARGET, C.CA_TARGET_PCT: 80,
                   C.CA_TRIP_TARGET: 100, C.CA_TRIP_UNTIL: until_future}, {})
    st = ca.target_status()
    assert st["target_pct"] == 100.0 and st["source"] == "trip"


@case
def test_target_status_smart_solar_available():
    ca, _ = build({C.CA_MODE: C.MODE_SMART_SOLAR, C.CA_TARGET_PCT: 70}, {})
    st = ca.target_status()
    assert st is not None and st["target_pct"] == 70.0 and st["source"] == "fixed"


@case
def test_target_status_unavailable_off_and_solar():
    # Strategies that don't charge TO a target → sensor unavailable (None), so
    # it never advertises a target nothing is honouring.
    for opts in ({}, {C.CA_MODE: C.MODE_OFF, C.CA_TARGET_PCT: 80},
                 {C.CA_MODE: C.MODE_SOLAR, C.CA_TARGET_PCT: 80}):
        ca, _ = build(opts, {})
        assert ca.target_status() is None, f"expected None for {opts!r}"


# ── price-cap gating in autostart ───────────────────────────────────
def _autostart_opts(cap):
    return {
        C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
        C.CA_TARGET_AUTOSTART: True,
        C.CA_PRICE_ENTITY: "sensor.price", C.CA_PRICE_CAP: cap,
    }


@case
def test_autostart_blocked_above_price_cap():
    states = {"sensor.soc": FakeState("50"), "sensor.price": FakeState("0.45")}
    ca, calls = build(_autostart_opts(0.40), states)
    ca._eval_target()
    assert calls == [], f"should not start above cap, got {calls}"


@case
def test_autostart_allowed_below_price_cap():
    states = {"sensor.soc": FakeState("50"), "sensor.price": FakeState("0.30")}
    ca, calls = build(_autostart_opts(0.40), states)
    ca._eval_target()
    assert calls == [True], f"should start below cap, got {calls}"


# ── solar cap: stop the charger's own solar past a level (solar_cap) ──
def _cap_ca(soc, cap=90, charging=True):
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_HANDBACK_SOLAR: True, C.CA_SOLAR_CAP_PCT: cap}
    ca, calls = build(opts, {"sensor.soc": FakeState(str(soc))})
    ca._eco_smart_supported = lambda: True
    ca._is_charging = lambda: charging
    return ca, calls


@case
def test_solar_cap_pauses_the_chargers_own_solar_and_holds():
    ca, calls = _cap_ca(91)
    ca._eval_target()
    assert calls == [False] and ca._cap_hold, (calls, ca._cap_hold)
    assert ca._resume_wanted() is False, "auto-resume must not undo the cap"


@case
def test_solar_cap_below_cap_leaves_solar_alone():
    ca, calls = _cap_ca(85)
    ca._eval_target()
    assert calls == [] and not ca._cap_hold, calls


@case
def test_solar_cap_releases_below_cap_or_when_off():
    ca, _ = _cap_ca(86, charging=False)
    ca._cap_hold = True
    ca._eval_target()
    assert not ca._cap_hold, "3 % below the cap: hand back to solar"
    ca, _ = _cap_ca(92, cap=None, charging=False)
    ca._cap_hold = True
    ca._eval_target()
    assert not ca._cap_hold, "cap turned off: release"


@case
def test_solar_cap_never_stops_its_own_charge_for_the_cap():
    # Our own top-up above target is stopped by the normal target rule, not
    # held as a solar-cap pause.
    ca, calls = _cap_ca(91)
    ca._we_started = True
    ca._finish_charge = lambda *a, **k: calls.append("finish")
    ca._eval_target()
    assert not ca._cap_hold and calls == ["finish"], (calls, ca._cap_hold)


# ── floor at any time (floor_guard) ─────────────────────────────────
class _PlannerOn:
    def mode(self):
        return "on"
    def night_target(self, resolved):
        return resolved


def _floor_ca(soc, charging=False, mins_to_window=600, planner=True):
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_TARGET_AUTOSTART: True, C.CA_WINDOW_ENABLED: True,
            C.CA_WINDOW_START: "00:00", C.CA_WINDOW_END: "06:00", C.CA_SOLAR_FLOOR_PCT: 50}
    ca, calls = build(opts, {"sensor.soc": FakeState(str(soc))})
    ca._planner = _PlannerOn() if planner else None
    ca._is_charging = lambda: charging
    ca._mins_to_window = lambda: mins_to_window
    # Outside the cheap window regardless of the clock: the tests run in UTC,
    # and 00:00 to 06:00 UTC is inside this 00:00 to 06:00 window, which made
    # these floor tests fail during those hours (found 6 Dec 2026).
    ca._window_decision = lambda soc, target: {
        "in_window": False, "allow_charge": False, "reason": "outside_window", "cost_warn": False}
    return ca, calls


@case
def test_floor_charges_below_the_floor_outside_the_window():
    ca, calls = _floor_ca(40)
    ca._eval_target()
    assert calls == [True] and ca._floor_charging, (calls, ca._floor_charging)


@case
def test_floor_waits_when_the_window_is_close_or_planner_off():
    ca, calls = _floor_ca(40, mins_to_window=60)
    ca._eval_target()
    assert calls == [] and not ca._floor_charging, calls
    ca, calls = _floor_ca(40, planner=False)
    ca._eval_target()
    assert calls == [] and not ca._floor_charging, calls


@case
def test_floor_charge_is_not_stopped_by_the_window_and_stops_at_the_floor():
    # Running floor charge outside the window: the window logic would stop our
    # own charge, the floor hold keeps it going.
    ca, calls = _floor_ca(45, charging=True)
    ca._floor_charging = True
    ca._we_started = True
    ca._eval_target()
    assert calls == [], calls
    # At the floor: stop and hand back.
    ca, calls = _floor_ca(50, charging=True)
    ca._floor_charging = True
    ca._we_started = True
    ca._finish_charge = lambda *a, **k: calls.append("finish")
    ca._eval_target()
    assert calls == ["finish"] and not ca._floor_charging, calls


@case
def test_floor_start_survives_the_window_and_start_now_stops_at_the_floor():
    """22 Nov: plugged in at 47 % at 13:44 with a 5 min grace. The next tick's
    window logic cancelled the countdown ('outside cheap window'), so 'Start
    now' fell back to the plain switch, the charge wasn't ours and ran past the
    50 % floor on grid power to 66 %."""
    sched = {}
    orig = ca_mod.async_call_later
    ca_mod.async_call_later = lambda hass, delay, cb: (
        sched.update(delay=delay, cb=cb) or (lambda: sched.update(cancelled=True)))
    try:
        ca, calls = _floor_ca(47)
        ca._opts[C.CA_AUTOSTART_GRACE_MIN] = 5
        # Like the real _set_charging: a start marks the charge as ours.
        ca._set_charging = lambda on: (calls.append(on), setattr(ca, "_we_started", bool(on)))
        ca._eval_target()                         # plug-in: countdown starts
        assert ca._floor_charging and ca._grace_pending is not None and calls == []
        ca._eval_target()                         # next tick: must not cancel it
        assert ca._grace_pending is not None and not sched.get("cancelled"), sched
        ca._on_action(type("E", (), {"data": {"action": C.CA_START_ACTION}})())
        assert calls == [True] and ca._we_started   # a tracked start, not the switch
        # At the floor: stop and hand back to solar.
        ca._is_charging = lambda: True
        ca.hass.states._m["sensor.soc"] = FakeState("50")
        ca._finish_charge = lambda *a, **k: calls.append("finish")
        ca._eval_target()
        assert calls == [True, "finish"] and not ca._floor_charging, calls
    finally:
        ca_mod.async_call_later = orig


@case
def test_floor_resets_when_its_start_never_happens():
    """'Not now' (or a failed start): the floor flag clears so it doesn't stick."""
    ca, calls = _floor_ca(47)
    ca._floor_charging = True                     # flagged, but nothing pending or running
    ca._eval_target()
    assert calls == [] and not ca._floor_charging   # stale flag cleared
    ca._eval_target()
    assert calls == [True] and ca._floor_charging   # next tick decides afresh: starts
    ca, calls = _floor_ca(47)
    ca._floor_charging = True
    ca._autostart_suppress_until = ca_mod.dt_util.utcnow() + ca_mod.timedelta(minutes=30)
    ca._eval_target()
    assert calls == [] and not ca._floor_charging, (calls, ca._floor_charging)


@case
def test_floor_waits_for_todays_solar_when_it_will_get_there():
    """Below the floor by day: no grid charge when today's remaining solar
    covers the gap with margin; a grid floor charge when it doesn't."""
    for left, expect in ((10.0, []), (2.0, [True]), (None, [True])):
        ca, calls = _floor_ca(47)
        ca._opts[C.CA_BATTERY_KWH] = 82.56        # 3 % = 2.5 kWh, x1.25 = 3.1 kWh
        ca._planner.solar_left_today_kwh = lambda now=None, v=left: v
        ca._eval_target()
        assert calls == expect, (left, calls)


@case
def test_critical_level_charges_then_hands_the_rest_to_the_sun():
    ca, calls = _floor_ca(15)
    ca._opts[C.CA_CRITICAL_PCT] = 20
    ca._opts[C.CA_BATTERY_KWH] = 82.56
    ca._planner.solar_left_today_kwh = lambda now=None: 40.0      # a sunny day
    ca._eval_target()
    assert calls == [True] and ca._floor_charge_to == 20, (calls, ca._floor_charge_to)
    ca._we_started = True
    ca._is_charging = lambda: True
    ca.hass.states._m["sensor.soc"] = FakeState("20")
    ca._finish_charge = lambda *a, **k: calls.append(("finish", a[1]))
    ca._eval_target()
    assert calls == [True, ("finish", 20)] and not ca._floor_charging, calls
    # Now at 20 % with a sunny forecast: no grid floor charge, the sun does the rest.
    ca._is_charging = lambda: False
    ca._eval_target()
    assert calls == [True, ("finish", 20)], calls


def _wait_ca(chance, wait=True, soc=28, departure_entity_state=None):
    ca, calls = _floor_ca(soc)
    ca._opts[C.CA_CRITICAL_PCT] = 30
    ca._opts[C.CA_BATTERY_KWH] = 82.56
    ca._opts[C.CA_TOPUP_WAIT_CHEAP] = wait
    ca._planner.solar_left_today_kwh = lambda now=None: 0.0    # no sun left today
    ca._planner.usage_chance = chance
    if departure_entity_state is not None:
        ca._opts[C.CA_DEPARTURE_ENTITY] = "sensor.next_departure"
        ca.hass.states._m["sensor.next_departure"] = FakeState(departure_entity_state)
    return ca, calls


@case
def test_topup_waits_for_the_cheap_window_when_the_car_stays_home():
    """'Wait for cheap hours': 28 % (below the 30 % critical level) outside the
    window, car usually home until then -> wait; usually out -> charge now."""
    ca, calls = _wait_ca(lambda t: 0.95)
    ca._eval_target()
    assert calls == [] and not ca._floor_charging, calls
    ca, calls = _wait_ca(lambda t: 0.2)                         # usually out
    ca._eval_target()
    assert calls == [True] and ca._floor_charge_to == 30, calls
    ca, calls = _wait_ca(lambda t: None)                        # no pattern yet
    ca._eval_target()
    assert calls == [True], calls
    ca, calls = _wait_ca(lambda t: 0.95, wait=False)            # option off
    ca._eval_target()
    assert calls == [True], calls
    # The floor (40 %, above critical) waits too, and starts when needed.
    ca, calls = _wait_ca(lambda t: 0.95, soc=40)
    ca._eval_target()
    assert calls == [], calls
    ca, calls = _wait_ca(lambda t: 0.2, soc=40)
    ca._eval_target()
    assert calls == [True] and ca._floor_charge_to == 50, calls


@case
def test_topup_charges_now_for_a_departure_before_the_window():
    soon = (dt_util.now() + timedelta(hours=2)).isoformat()
    ca, calls = _wait_ca(lambda t: 0.95, departure_entity_state=soon)
    ca._eval_target()
    assert calls == [True], calls
    later = (dt_util.now() + timedelta(hours=30)).isoformat()   # after the window
    ca, calls = _wait_ca(lambda t: 0.95, departure_entity_state=later)
    ca._eval_target()
    assert calls == [], calls
    ca, calls = _wait_ca(lambda t: 0.95, departure_entity_state="unknown")
    ca._eval_target()
    assert calls == [], calls


def _iso_in(hours):
    return (dt_util.now() + timedelta(hours=hours)).replace(microsecond=0).isoformat()


@case
def test_departure_calendar_events_and_keyword():
    ca, _ = build({C.CA_DEPARTURE_ENTITY: "calendar.family"}, {})
    ca._cal_events = [{"start": _iso_in(2), "summary": "Swimming"},
                      {"start": _iso_in(5), "summary": "Airport run"},
                      {"start": dt_util.now().date().isoformat(), "summary": "All day"}]
    d = ca._departure_entity_time()
    assert d is not None and abs((d - dt_util.now()).total_seconds() - 7200) < 5, d
    ca._opts[C.CA_DEPARTURE_KEYWORD] = "airport"
    d = ca._departure_entity_time()
    assert d is not None and abs((d - dt_util.now()).total_seconds() - 18000) < 5, d
    ca._opts[C.CA_DEPARTURE_KEYWORD] = "holiday"
    assert ca._departure_entity_time() is None


@case
def test_departure_calendar_falls_back_to_entity_attributes():
    start = (dt_util.now() + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
    st = FakeState("off")
    st.attributes = {"message": "Drive to Bob", "all_day": False, "start_time": start,
                     "end_time": start, "location": "", "description": ""}
    ca, _ = build({C.CA_DEPARTURE_ENTITY: "calendar.family"}, {"calendar.family": st})
    assert ca._cal_events is None
    d = ca._departure_entity_time()
    assert d is not None and abs((d - dt_util.now()).total_seconds() - 10800) < 61, d
    st.attributes = {**st.attributes, "all_day": True}
    assert ca._departure_entity_time() is None
    ca, _ = build({C.CA_DEPARTURE_ENTITY: "calendar.gone"}, {})     # no entity at all
    assert ca._departure_entity_time() is None


@case
def test_refresh_calendar_calls_get_events_and_keeps_last_on_failure():
    import asyncio
    seen = {}

    class _Services:
        fail = False
        async def async_call(self, domain, service, data, blocking=False, return_response=False):
            seen.update(domain=domain, service=service, data=data,
                        blocking=blocking, return_response=return_response)
            if self.fail:
                raise RuntimeError("calendar down")
            return {"calendar.family": {"events": [{"start": _iso_in(2), "summary": "x"}]}}

    ca, _ = build({C.CA_DEPARTURE_ENTITY: "calendar.family"}, {})
    ca.hass.services = _Services()
    asyncio.run(ca._refresh_calendar())
    assert seen == {"domain": "calendar", "service": "get_events",
                    "data": {"entity_id": "calendar.family", "duration": {"hours": 36}},
                    "blocking": True, "return_response": True}, seen
    assert len(ca._cal_events) == 1
    ca.hass.services.fail = True
    asyncio.run(ca._refresh_calendar())
    assert len(ca._cal_events) == 1                 # kept the last good list
    ca._opts[C.CA_DEPARTURE_ENTITY] = "sensor.next_departure"   # not a calendar: no call
    seen.clear()
    asyncio.run(ca._refresh_calendar())
    assert seen == {}


@case
def test_calendar_departure_before_the_window_makes_the_topup_charge_now():
    ca, calls = _wait_ca(lambda t: 0.95)               # usually home: would wait
    ca._opts[C.CA_DEPARTURE_ENTITY] = "calendar.family"
    ca._opts[C.CA_DEPARTURE_KEYWORD] = "drive"
    ca._cal_events = [{"start": _iso_in(3), "summary": "Drive to the coast"}]
    ca._eval_target()
    assert calls == [True], calls
    ca, calls = _wait_ca(lambda t: 0.95)
    ca._opts[C.CA_DEPARTURE_ENTITY] = "calendar.family"
    ca._opts[C.CA_DEPARTURE_KEYWORD] = "drive"
    ca._cal_events = [{"start": _iso_in(3), "summary": "Book club"}]   # no keyword match
    ca._eval_target()
    assert calls == [], calls


# ── skip the overnight grid charge at or above a level (night_skip) ──
def _skip_opts(level, **extra):
    # No nights chosen = every night, so these don't depend on today's weekday.
    return {C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_TARGET_AUTOSTART: True, C.CA_SKIP_NIGHT_ABOVE: level, **extra}


@case
def test_night_skip_at_or_above_level_does_not_start():
    ca, calls = build(_skip_opts(60), {"sensor.soc": FakeState("65")})
    ca._eval_target()
    assert calls == [], f"at/above the skip level: no grid charge, got {calls}"
    st = ca.target_status()
    assert st["source"] == "night-skip" and st["target_pct"] == 65.0, st


@case
def test_night_skip_below_level_charges_as_usual():
    ca, calls = build(_skip_opts(60), {"sensor.soc": FakeState("55")})
    ca._eval_target()
    assert calls == [True], f"below the skip level: charge as usual, got {calls}"
    assert ca.target_status()["source"] == "fixed"


@case
def test_night_skip_off_or_unknown_soc_charges_as_usual():
    ca, calls = build(_skip_opts(None), {"sensor.soc": FakeState("65")})
    ca._eval_target()
    assert calls == [True], "skip off: charge to the target"
    ca, _ = build(_skip_opts(60), {"sensor.soc": FakeState("unavailable")})
    assert ca.target_status()["source"] == "fixed", "unknown SOC: no skip"


@case
def test_night_skip_never_cuts_a_charge_the_assistant_started():
    # Started at 58 % (below 60); crossing 60 mid-charge must not stop it.
    ca, _ = build(_skip_opts(60), {"sensor.soc": FakeState("61")})
    ca._own_record = {"t": 1}
    assert ca._target_pct() == 80.0


@case
def test_night_skip_trip_target_still_wins():
    until = (dt_util.utcnow() + timedelta(hours=6)).isoformat()
    ca, _ = build(_skip_opts(60, **{C.CA_TRIP_TARGET: 100, C.CA_TRIP_UNTIL: until}),
                  {"sensor.soc": FakeState("65")})
    assert ca._target_pct() == 100.0


@case
def test_trip_target_keeps_charging_past_daily():
    # SOC 90 is above the daily 80 (would stop) but below the active trip 100.
    until_future = (dt_util.utcnow() + timedelta(hours=6)).isoformat()
    opts = {
        C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
        C.CA_TARGET_AUTOSTART: True,
        C.CA_TRIP_TARGET: 100, C.CA_TRIP_UNTIL: until_future,
    }
    states = {"sensor.soc": FakeState("90")}
    ca, calls = build(opts, states)
    ca._eval_target()
    assert calls == [True], f"trip target should keep charging, got {calls}"


# ── hand back to native solar (target = overnight grid floor) ───────
def _handback_opts():
    return {
        C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
        C.CA_TARGET_PCT: 50, C.CA_TARGET_AUTOSTART: True,
        C.CA_HANDBACK_SOLAR: True,
    }


@case
def test_handback_does_not_stop_native_solar_past_floor():
    # Above the floor, charging, but WE didn't start it (native Eco-Smart solar
    # filling for free) → must NOT be stopped.
    ca, calls = build(_handback_opts(), {"sensor.soc": FakeState("60")})
    ca._eco_smart_supported = lambda: True
    ca._is_charging = lambda: True
    ca._we_started = False
    ca._eval_target()
    assert calls == [], f"native solar past the floor must not be stopped, got {calls}"


@case
def test_handback_stops_our_own_topup_at_floor():
    # Our own overnight grid top-up reaching the floor still stops (then the
    # finish path hands control back to native solar).
    ca, calls = build(_handback_opts(), {"sensor.soc": FakeState("60")})
    ca._eco_smart_supported = lambda: True
    ca._is_charging = lambda: True
    ca._we_started = True
    # Capture the stop decision without the async finish-verify machinery.
    ca._finish_charge = lambda soc, target, **k: calls.append(False)
    ca._eval_target()
    assert calls == [False], f"our own top-up at the floor should stop, got {calls}"


@case
def test_hard_cap_stops_any_charge_when_handback_off():
    # Default (no handback): the target is a hard cap — stop even a charge we
    # didn't start.
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
            C.CA_TARGET_PCT: 50, C.CA_TARGET_AUTOSTART: True}
    ca, calls = build(opts, {"sensor.soc": FakeState("60")})
    ca._is_charging = lambda: True
    ca._we_started = False
    ca._finish_charge = lambda soc, target, **k: calls.append(False)
    ca._eval_target()
    assert calls == [False], f"hard cap should stop any charge at/above target, got {calls}"


@case
def test_handback_requires_native_eco():
    # Without native Eco-Smart there's nothing to hand back to, so handback is a
    # no-op and the hard cap applies (stop the native charge).
    ca, calls = build(_handback_opts(), {"sensor.soc": FakeState("60")})
    ca._eco_smart_supported = lambda: False
    ca._is_charging = lambda: True
    ca._we_started = False
    ca._finish_charge = lambda soc, target, **k: calls.append(False)
    ca._eval_target()
    assert calls == [False], f"no native eco → hard cap stops, got {calls}"


# ── periodic battery-balance target ─────────────────────────────────
@case
def test_balance_due_raises_target_to_100():
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_TARGET_PCT: 50,
            C.CA_BALANCE_ENABLED: True}
    ca, _ = build(opts, {})
    ca._last_balance = None   # never balanced → due
    st = ca.target_status()
    assert st["target_pct"] == 100.0 and st["source"] == "balance", st


@case
def test_balance_not_due_keeps_floor():
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_TARGET_PCT: 50,
            C.CA_BALANCE_ENABLED: True, C.CA_BALANCE_INTERVAL_DAYS: 7}
    ca, _ = build(opts, {})
    ca._last_balance = dt_util.now().date().isoformat()   # balanced today
    st = ca.target_status()
    assert st["target_pct"] == 50.0 and st["source"] == "fixed", st


@case
def test_balance_disabled_ignores_schedule():
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_TARGET_PCT: 50}
    ca, _ = build(opts, {})
    ca._last_balance = None
    st = ca.target_status()
    assert st["target_pct"] == 50.0 and st["source"] == "fixed", st


@case
def test_balance_target_clamped_to_100():
    # An out-of-range balance target (e.g. a GUI typo of 200%) must clamp to 100
    # — otherwise it's unreachable and the balance re-triggers every night.
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_TARGET_PCT: 50,
            C.CA_BALANCE_ENABLED: True, C.CA_BALANCE_TARGET_PCT: 200}
    ca, _ = build(opts, {})
    ca._last_balance = None   # due
    assert ca._balance_target() == 100.0
    st = ca.target_status()
    assert st["target_pct"] == 100.0 and st["source"] == "balance", st


# ── balance from low (BYD style, about 30% to 100%, 30 Nov 2026) ─────
def _from_low(soc, **extra):
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_TARGET_PCT: 85, C.CA_SOC_ENTITY: "sensor.soc",
            C.CA_BALANCE_ENABLED: True, C.CA_BALANCE_MODE: "from_low",
            C.CA_BALANCE_START_PCT: 30, **extra}
    ca, calls = build(opts, {"sensor.soc": FakeState(str(soc))})
    ca._last_balance = "2026-11-14"   # due
    return ca


@case
def test_from_low_waits_for_a_low_night():
    """30 Nov: due, but the car is at 68%, not a real balance night."""
    ca = _from_low(68)
    st = ca.target_status()
    assert st["source"] == "fixed" and st["target_pct"] == 85.0, st
    assert ca._balance_cycle is None


@case
def test_from_low_starts_at_the_start_level_and_holds():
    ca = _from_low(28)
    st = ca.target_status()
    assert st["source"] == "balance" and st["target_pct"] == 100.0, st
    assert ca._balance_cycle["started"] == dt_util.now().date().isoformat()
    assert ca._balance_cycle["soc"] == 28.0
    # Charged overnight past the start level: still a balance until it's reached.
    ca.hass.states._m["sensor.soc"] = FakeState("86")
    assert ca.target_status()["source"] == "balance"


@case
def test_from_low_needs_the_car_plugged_in():
    ca = _from_low(25)
    ca._plugged_in = lambda: None
    assert ca.target_status()["source"] == "fixed"
    assert ca._balance_cycle is None


@case
def test_from_low_only_a_low_start_counts_as_done():
    ca = _from_low(100)
    ca._note_balance_reached(100.0)                 # 100% but never started low
    assert ca._last_balance == "2026-11-14"
    ca._balance_cycle = {"started": dt_util.now().date().isoformat(), "soc": 28}
    ca._note_balance_reached(100.0)
    assert ca._last_balance == dt_util.now().date().isoformat()
    assert ca._balance_cycle is None


@case
def test_from_low_cycle_lapses_after_three_days():
    ca = _from_low(70)
    old = (dt_util.now().date() - timedelta(days=3)).isoformat()
    ca._balance_cycle = {"started": old, "soc": 28}
    assert ca.target_status()["source"] == "fixed"
    assert ca._balance_cycle is None


@case
def test_from_low_reminds_once_when_overdue():
    ca = _from_low(70)
    ca._last_balance = (dt_util.now().date() - timedelta(days=14)).isoformat()
    sent = []
    ca._send_notification = lambda *a, **k: sent.append(k.get("message_override"))
    ca._maybe_balance_reminder()
    ca._maybe_balance_reminder()
    assert len(sent) == 1 and "at or below 30%" in sent[0], sent
    ca2 = _from_low(70, **{C.CA_BALANCE_REMIND: False})
    ca2._last_balance = ca._last_balance
    ca2._send_notification = lambda *a, **k: sent.append("x")
    ca2._maybe_balance_reminder()
    assert len(sent) == 1


@case
def test_any_mode_is_unchanged_and_never_reminds():
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_TARGET_PCT: 85, C.CA_SOC_ENTITY: "sensor.soc",
            C.CA_BALANCE_ENABLED: True}
    ca, _ = build(opts, {"sensor.soc": FakeState("68")})
    ca._last_balance = "2026-11-01"
    assert ca.target_status()["source"] == "balance"   # any level, as before
    sent = []
    ca._send_notification = lambda *a, **k: sent.append(1)
    ca._maybe_balance_reminder()
    assert sent == []


# ── notice when the car draws below what the charger offers (3 Dec 2026) ──
def _rate_ca(limited_now: bool, **extra):
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_TARGET_PCT: 80, **extra}
    ca, _ = build(opts, {})
    now = dt_util.utcnow().timestamp()
    s = [[now - 3 * 86400 + m * 60, 7.03, 1] for m in range(120)]      # full speed before
    kw = 2.88 if limited_now else 7.02
    s += [[now - 3600 + m * 60, kw, 1] for m in range(60)]              # the latest charge
    ca._rate_samples = s
    sent = []
    ca._send_notification = lambda *a, **k: sent.append(k.get("message_override"))
    return ca, sent


@case
def test_rate_notice_once_when_a_limit_starts():
    ca, sent = _rate_ca(True)
    assert ca.charge_wall_kw() == 2.88
    ca.charge_wall_kw()
    ca.charge_wall_kw()
    assert len(sent) == 1 and "2.9 kW" in sent[0] and "7.0 kW" in sent[0], sent
    assert ca._rate_notice is True


@case
def test_rate_notice_back_to_full_speed():
    ca, sent = _rate_ca(False)
    ca._rate_notice = True              # a limit notice was sent before
    assert ca.charge_wall_kw() == 7.03
    assert sent == ["Charging is back to full speed (7.0 kW)."], sent
    assert ca._rate_notice is False
    ca.charge_wall_kw()
    assert len(sent) == 1


@case
def test_rate_notice_not_repeated_after_a_restart():
    ca, sent = _rate_ca(True)
    ca._rate_notice = True              # restored from the Store
    ca.charge_wall_kw()
    assert sent == []


@case
def test_rate_notice_can_be_turned_off():
    ca, sent = _rate_ca(True, **{C.CA_RATE_LIMIT_NOTIFY: False})
    assert ca.charge_wall_kw() == 2.88   # still plans at the real rate
    assert sent == [] and ca._rate_notice is False


@case
def test_full_speed_sends_nothing():
    ca, sent = _rate_ca(False)
    ca.charge_wall_kw()
    assert sent == []


@case
def test_overnight_balance_may_start_before_the_window():
    """Finish overnight: 30% to 100% at 2.9 kW can't fit 00:00 to 06:00, so the
    window end becomes the deadline and a pre-start is allowed."""
    extra = {C.CA_BALANCE_FINISH: "overnight", C.CA_WINDOW_ENABLED: True,
             C.CA_WINDOW_START: "00:00", C.CA_WINDOW_END: "06:00",
             C.CA_BATTERY_KWH: 82.56}
    ca = _from_low(28, **extra)
    ca._charge_kw = lambda: 2.5
    ca._balance_cycle = {"started": dt_util.now().date().isoformat(), "soc": 28}
    assert ca._overnight_balance() is True
    ca2 = _from_low(28, **{**extra, C.CA_BALANCE_FINISH: "cheap"})
    ca2._balance_cycle = dict(ca._balance_cycle)
    assert ca2._overnight_balance() is False

    # The window check gets a pre-start with the window end as the deadline.
    seen = {}
    real = ca_mod.charge_window.evaluate
    ca_mod.charge_window.evaluate = lambda now_min, **kw: seen.update(kw) or {
        "in_window": False, "allow_charge": True, "reason": "x", "cost_warn": True}
    try:
        ca._window_decision(28.0, 100.0)
        assert seen["prestart"] is True, seen
        assert seen["minutes_needed"] > 6 * 60, seen      # 30 to 100% at 2.5 kW
        assert 0 <= seen["minutes_to_departure"] < 24 * 60, seen
        seen.clear()
        ca2._window_decision(28.0, 100.0)
        assert seen["prestart"] is False, seen            # cheap: no pre-start
    finally:
        ca_mod.charge_window.evaluate = real


# ── surplus-source derivation ───────────────────────────────────────
@case
def test_surplus_value_grid_export_negative():
    opts = {C.CA_SURPLUS_SOURCE: "grid", C.CA_GRID_ENTITY: "sensor.grid",
            C.CA_GRID_EXPORT_NEGATIVE: True}
    ca, _ = build(opts, {"sensor.grid": FakeState("-1500")})
    assert ca._surplus_value() == 1500.0


@case
def test_surplus_value_solar_minus_load():
    opts = {C.CA_SURPLUS_SOURCE: "solar_load",
            C.CA_SOLAR_ENTITY: "sensor.solar", C.CA_LOAD_ENTITY: "sensor.load"}
    ca, _ = build(opts, {"sensor.solar": FakeState("4000"), "sensor.load": FakeState("1500")})
    assert ca._surplus_value() == 2500.0


# ── allowed charging window (composable) ────────────────────────────
def _hhmm(delta_h):
    return (dt_util.now() + timedelta(hours=delta_h)).strftime("%H:%M")


@case
def test_autostart_blocked_outside_window():
    # Window is 2–3h from now (now is outside it) → autostart must wait.
    opts = {C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_TARGET_AUTOSTART: True, C.CA_WINDOW_ENABLED: True,
            C.CA_WINDOW_START: _hhmm(2), C.CA_WINDOW_END: _hhmm(3)}
    ca, calls = build(opts, {"sensor.soc": FakeState("50")})
    ca._eval_target()
    assert calls == [], f"outside window should not start, got {calls}"


@case
def test_autostart_allowed_inside_window():
    # Window spans now (−1h..+1h) → autostart fires.
    opts = {C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_TARGET_AUTOSTART: True, C.CA_WINDOW_ENABLED: True,
            C.CA_WINDOW_START: _hhmm(-1), C.CA_WINDOW_END: _hhmm(1)}
    ca, calls = build(opts, {"sensor.soc": FakeState("50")})
    ca._eval_target()
    assert calls == [True], f"inside window should start, got {calls}"


@case
def test_smart_solar_starts_on_solar_even_outside_window():
    # Surplus available → charge from solar (free), ignoring the window.
    opts = {C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_SURPLUS_SOURCE: "entity", C.CA_SURPLUS_ENTITY: "sensor.surplus",
            C.CA_SURPLUS_START: 1.0, C.CA_SURPLUS_DEBOUNCE: 0, C.CA_WINDOW_ENABLED: True,
            C.CA_WINDOW_START: _hhmm(2), C.CA_WINDOW_END: _hhmm(3)}
    ca, calls = build(opts, {"sensor.soc": FakeState("50"), "sensor.surplus": FakeState("2000")})
    ca._eval_smart_solar()
    assert calls == [True], f"solar surplus should start, got {calls}"


@case
def test_smart_solar_grid_blocked_outside_window():
    # No surplus + outside the window → don't pull grid.
    opts = {C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_SURPLUS_SOURCE: "entity", C.CA_SURPLUS_ENTITY: "sensor.surplus",
            C.CA_SURPLUS_START: 1.0, C.CA_WINDOW_ENABLED: True,
            C.CA_WINDOW_START: _hhmm(2), C.CA_WINDOW_END: _hhmm(3)}
    ca, calls = build(opts, {"sensor.soc": FakeState("50"), "sensor.surplus": FakeState("0")})
    ca._eval_smart_solar()
    assert calls == [], f"no solar + outside window should wait, got {calls}"


@case
def test_smart_solar_grid_allowed_inside_window():
    # No surplus but inside the cheap window → grid top-up allowed.
    opts = {C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_SURPLUS_SOURCE: "entity", C.CA_SURPLUS_ENTITY: "sensor.surplus",
            C.CA_SURPLUS_START: 1.0, C.CA_WINDOW_ENABLED: True,
            C.CA_WINDOW_START: _hhmm(-1), C.CA_WINDOW_END: _hhmm(1)}
    ca, calls = build(opts, {"sensor.soc": FakeState("50"), "sensor.surplus": FakeState("0")})
    ca._eval_smart_solar()
    assert calls == [True], f"inside window grid top-up should start, got {calls}"


@case
def test_smart_solar_charges_above_target_on_solar():
    # Above the SOC target but solar surplus available → keep grabbing free solar
    # (the target only caps GRID top-up, never free solar).
    opts = {C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_SURPLUS_SOURCE: "entity", C.CA_SURPLUS_ENTITY: "sensor.surplus",
            C.CA_SURPLUS_START: 1.0, C.CA_SURPLUS_DEBOUNCE: 0}
    ca, calls = build(opts, {"sensor.soc": FakeState("85"), "sensor.surplus": FakeState("2000")})
    ca._eval_smart_solar()
    assert calls == [True], f"solar should charge past target, got {calls}"


@case
def test_smart_solar_stops_above_target_without_solar():
    # Above target with no surplus → stop the (grid) charge.
    opts = {C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_SURPLUS_SOURCE: "entity", C.CA_SURPLUS_ENTITY: "sensor.surplus",
            C.CA_SURPLUS_START: 1.0, C.CA_SURPLUS_DEBOUNCE: 0}
    ca, calls = build(opts, {"sensor.soc": FakeState("85"), "sensor.surplus": FakeState("0")})
    ca._is_charging = lambda: True
    ca._we_started = True
    ca._eval_smart_solar()
    assert calls == [False], f"no solar above target should stop, got {calls}"


@case
def test_smart_solar_stops_at_solar_ceiling():
    # At the solar ceiling (default 100%) even surplus stops it — battery full.
    opts = {C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_SURPLUS_SOURCE: "entity", C.CA_SURPLUS_ENTITY: "sensor.surplus",
            C.CA_SURPLUS_START: 1.0}
    ca, calls = build(opts, {"sensor.soc": FakeState("100"), "sensor.surplus": FakeState("2000")})
    ca._is_charging = lambda: True
    ca._we_started = True
    ca._eval_smart_solar()
    assert calls == [False], f"at solar ceiling should stop, got {calls}"


@case
def test_solar_ceiling_default_and_custom():
    ca, _ = build({}, {})
    assert ca._solar_ceiling() == 100.0
    ca._opts[C.CA_SOLAR_MAX_SOC] = 90
    assert ca._solar_ceiling() == 90.0


@case
def test_window_prestart_for_departure():
    # Outside the window, but departure is close and we need more time than
    # remains → pre-start (and flag the pricier charge).
    opts = {C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_WINDOW_ENABLED: True, C.CA_WINDOW_PRESTART: True,
            C.CA_WINDOW_START: _hhmm(5), C.CA_WINDOW_END: _hhmm(6),
            C.CA_DEPARTURE: _hhmm(1), C.CA_BATTERY_KWH: 60, C.CA_CHARGE_POWER_KW: 7.4}
    ca, _ = build(opts, {"sensor.soc": FakeState("50")})
    d = ca._window_decision(50.0, 80.0)
    assert d["allow_charge"] is True and d["reason"] == "prestart_for_departure"
    assert d["cost_warn"] is True


# ── reminder "what will happen" plan clause ─────────────────────────
@case
def test_plan_clause_target_autostart_plug_aware():
    # Plugged in (build() default) → "now that it's plugged in".
    ca, _ = build({C.CA_MODE: C.MODE_TARGET, C.CA_TARGET_PCT: 80,
                   C.CA_TARGET_AUTOSTART: True}, {})
    assert ca._plan_clause() == "will charge to 80% now that it's plugged in"
    # Unplugged → "as soon as you plug in" (the real nudge scenario).
    ca._plugged_in = lambda: False
    assert ca._plan_clause() == "will charge to 80% as soon as you plug in"


@case
def test_plan_clause_target_autostart_window():
    # Window wording is plug-state-independent (no contradiction either way).
    ca, _ = build({C.CA_MODE: C.MODE_TARGET, C.CA_TARGET_PCT: 80,
                   C.CA_TARGET_AUTOSTART: True, C.CA_WINDOW_ENABLED: True,
                   C.CA_WINDOW_START: "00:00", C.CA_WINDOW_END: "06:00"}, {})
    assert ca._plan_clause() == "will charge to 80% in the 00:00–06:00 window"


@case
def test_plan_clause_target_manual():
    ca, _ = build({C.CA_MODE: C.MODE_TARGET, C.CA_TARGET_PCT: 80,
                   C.CA_TARGET_AUTOSTART: False}, {})
    # Plugged in (build() default) → already-plugged manual wording.
    assert ca._plan_clause() == "plugged in — tap Start to charge to 80%"
    ca._plugged_in = lambda: False
    assert ca._plan_clause() == "plug in, then tap Start to charge to 80%"


@case
def test_plan_clause_solar_and_smart_solar():
    ca, _ = build({C.CA_MODE: C.MODE_SOLAR}, {})
    assert "spare solar" in ca._plan_clause()
    ca2, _ = build({C.CA_MODE: C.MODE_SMART_SOLAR, C.CA_TARGET_PCT: 90}, {})
    assert ca2._plan_clause().startswith("will use solar first")


@case
def test_plan_clause_reminder_only_is_none():
    # No acting strategy (reminder-only / off) → None, so the caller falls back
    # to the charger's native next-charge time.
    assert build({C.CA_MODE: C.MODE_REMINDER}, {})[0]._plan_clause() is None
    assert build({C.CA_MODE: C.MODE_OFF}, {})[0]._plan_clause() is None


# ── auto-start grace period + managed override ──────────────────────
@case
def test_grace_minutes_parse():
    assert build({C.CA_AUTOSTART_GRACE_MIN: "5"}, {})[0]._grace_minutes() == 5
    assert build({}, {})[0]._grace_minutes() == 0
    assert build({C.CA_AUTOSTART_GRACE_MIN: "bad"}, {})[0]._grace_minutes() == 0


@case
def test_grace_defers_then_fires():
    # With a grace period the autostart is scheduled, not immediate; firing the
    # scheduled callback then starts.
    sched = {}
    orig = ca_mod.async_call_later
    ca_mod.async_call_later = lambda hass, delay, cb: (
        sched.update(delay=delay, cb=cb) or (lambda: sched.update(cancelled=True))
    )
    try:
        ca, calls = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                           C.CA_TARGET_PCT: 80, C.CA_TARGET_AUTOSTART: True,
                           C.CA_AUTOSTART_GRACE_MIN: 5},
                          {"sensor.soc": FakeState("50")})
        ca._eval_target()
        assert calls == [], f"grace should defer, got {calls}"
        assert sched.get("delay") == 300 and ca._grace_pending is not None
        sched["cb"](None)                      # grace timer fires
        assert calls == [True], f"grace fire should start, got {calls}"
        assert ca._grace_pending is None
    finally:
        ca_mod.async_call_later = orig


@case
def test_grace_cancel_blocks_start():
    sched = {}
    orig = ca_mod.async_call_later
    ca_mod.async_call_later = lambda hass, delay, cb: (
        sched.update(cb=cb) or (lambda: None)
    )
    try:
        ca, calls = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                           C.CA_TARGET_PCT: 80, C.CA_TARGET_AUTOSTART: True,
                           C.CA_AUTOSTART_GRACE_MIN: 5},
                          {"sensor.soc": FakeState("50")})
        ca._eval_target()
        assert ca._grace_pending is not None
        ca._cancel_grace("test")
        assert ca._grace_pending is None and calls == []
    finally:
        ca_mod.async_call_later = orig


@case
def test_autostart_suppressed_blocks_start():
    ca, calls = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                       C.CA_TARGET_PCT: 80, C.CA_TARGET_AUTOSTART: True},
                      {"sensor.soc": FakeState("50")})
    ca._autostart_suppress_until = dt_util.utcnow() + timedelta(minutes=30)
    ca._eval_target()
    assert calls == [], f"'Not now' suppression should block start, got {calls}"


@case
def test_finish_charge_stops_and_verifies():
    sched = {}
    orig = ca_mod.async_call_later
    ca_mod.async_call_later = lambda hass, delay, cb: (
        sched.update(delay=delay, cb=cb) or (lambda: None))
    try:
        ca, calls = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                           C.CA_TARGET_PCT: 80}, {})
        ca._finish_charge(80.0, 80.0)
        assert calls == [False], f"finish should issue stop, got {calls}"
        assert ca._reached_target is True
        assert ca._finishing is not None and sched.get("delay") == 18
        # build()'s _is_charging is False → verify confirms the stop took.
        sched["cb"](None)
        assert ca._finishing is None, "confirmed stop should clear finishing"
    finally:
        ca_mod.async_call_later = orig


@case
def test_finish_retries_when_stop_ignored():
    sched = {}
    orig = ca_mod.async_call_later
    ca_mod.async_call_later = lambda hass, delay, cb: (sched.update(cb=cb) or (lambda: None))
    try:
        ca, calls = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                           C.CA_TARGET_PCT: 80}, {})
        # Charger keeps ignoring Stop → live power stays high (finish-verify reads
        # charger_realtime.cp, not just _is_charging, to ignore a ramp-down tail).
        ca._coordinator().data["charger_realtime"] = {"cp": 7.0}
        ca._finish_charge(80.0, 80.0)
        assert calls == [False]
        sched["cb"](None); assert calls == [False, False]           # retry 2
        sched["cb"](None); assert calls == [False, False, False]    # retry 3
        sched["cb"](None)                                           # cap hit → give up
        assert ca._finishing is None
        assert calls == [False, False, False], f"no stops past the cap, got {calls}"
    finally:
        ca_mod.async_call_later = orig


@case
def test_finish_ignores_rampdown_tail():
    # A small ramp-down power tail (0.3 kW) after Stop must read as STOPPED, not
    # "charger ignored the Stop" — otherwise it false-alarms (the user hit this).
    sched = {}
    orig = ca_mod.async_call_later
    ca_mod.async_call_later = lambda hass, delay, cb: (sched.update(cb=cb) or (lambda: None))
    try:
        ca, calls = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                           C.CA_TARGET_PCT: 80}, {})
        ca._coordinator().data["charger_realtime"] = {"cp": 0.3}  # ramp-down tail
        ca._finish_charge(80.0, 80.0)
        assert calls == [False]
        sched["cb"](None)                       # verify fires
        assert ca._finishing is None, "ramp-down tail should count as stopped"
        assert calls == [False], "must NOT retry a Stop that already took"
    finally:
        ca_mod.async_call_later = orig


@case
def test_initial_plugin_starts_within_deadband():
    # Fresh plug-in at 77% with target 80% (only 3% gap) MUST start — the wide
    # 5% deadband only applies after we've already reached target.
    ca, calls = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                       C.CA_TARGET_PCT: 80, C.CA_TARGET_AUTOSTART: True},
                      {"sensor.soc": FakeState("77")})
    ca._eval_target()
    assert calls == [True], f"fresh plug-in below target should start, got {calls}"


@case
def test_no_reflap_after_target():
    # After reaching target, a small drop (77 vs 80) must NOT restart (anti-flap).
    ca, calls = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                       C.CA_TARGET_PCT: 80, C.CA_TARGET_AUTOSTART: True},
                      {"sensor.soc": FakeState("77")})
    ca._reached_target = True
    ca._eval_target()
    assert calls == [], f"within 5% deadband after target should not restart, got {calls}"


@case
def test_unplug_resets_reached_target():
    ca, _ = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                   C.CA_TARGET_PCT: 80, C.CA_TARGET_AUTOSTART: True},
                  {"sensor.soc": FakeState("77")})
    ca._reached_target = True
    ca._plugged_in = lambda: False
    ca._eval_target()
    assert ca._reached_target is False, "unplug should reset the anti-flap flag"


@case
def test_is_paused_reads_gen():
    ca, _ = build({C.CA_MODE: C.MODE_TARGET}, {})
    coord = ca._coordinator()
    coord.data["raw_status"] = {"gen": 0}
    assert ca._is_paused() is False
    coord.data["raw_status"] = {"gen": 1}
    assert ca._is_paused() is True


@case
def test_charger_adapter_eco_and_resume():
    import asyncio
    import json as _json
    from wallbox_gateway.charger_control import WallboxGatewayCharger, ECO_DISABLED

    sent = []

    class FakeClient:
        async def get(self, url): sent.append(("get", url))
        async def command(self, payload): sent.append(("command", payload))
        async def bapi(self, met, par=None, wait_ms=None): sent.append(("bapi", met, par))

    class FakeCoord2:
        def __init__(self):
            self.client = FakeClient()
            self.data = {"eco_smart": {"mode": 1, "power_pct": 80}}

    ch = WallboxGatewayCharger(FakeCoord2())
    assert ch.eco_mode() == 1                       # Full Green

    async def _run():
        await ch.set_eco_mode(ECO_DISABLED)
        await ch.resume()
    asyncio.run(_run())

    eco_calls = [c for c in sent if c[0] == "bapi" and c[1] == "s_ecos"]
    assert eco_calls and _json.loads(eco_calls[0][2])["esm"] == 0, sent
    # The resume is owner-tagged (27 Oct): untagged, the gateway logged it as
    # "manual" and the assistant read its own hand-back as a manual override.
    resumes = [c[1] for c in sent if c[0] == "command" and c[1].get("action") == "resume"]
    assert resumes and resumes[0].get("owner") == "integration", sent
    assert not any(c[0] == "get" and "resume" in c[1] for c in sent), sent


# ── native-schedule import: decode round-trips ──────────────────────
@case
def test_schedule_time_roundtrip():
    import wallbox_gateway.schedule as sch
    for t in ("00:00", "06:30", "23:15"):
        utc_int = sch._local_hhmm_to_utc_int(None, t)
        assert sch._utc_int_to_local_hhmm(utc_int) == t, f"round-trip failed for {t}"


@case
def test_schedule_days_roundtrip():
    import wallbox_gateway.schedule as sch
    arr = sch._days_array(["mon", "wed", "sun"])
    assert set(sch._days_from_array(arr)) == {"mon", "wed", "sun"}


@case
def test_schedule_days_bitmask():
    # r_schs reads days back as a bitmask int, Sunday-first (bit0=Sun..bit6=Sat);
    # see issue #11. Returned in _DAY_ORDER (Sun-first) order.
    import wallbox_gateway.schedule as sch
    assert sch._days_from_array(127) == ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]
    assert sch._days_from_array(62) == ["mon", "tue", "wed", "thu", "fri"]  # Wallbox app: Mon-Fri = 62
    assert sch._days_from_array(1) == ["sun"]                                # Sunday = 1
    assert sch._days_from_array(32) == ["fri"]     # bit5 = Friday (Sun-first)
    assert sch._days_from_array(64) == ["sat"]     # bit6 = Saturday
    assert sch._days_from_array(0) == []


@case
def test_decode_native_schedule_shape():
    import wallbox_gateway.schedule as sch
    # Sun-first bit array for Mon-Fri: [sun=0, mon=1, tue=1, wed=1, thu=1, fri=1, sat=0].
    row = {"sid": 2, "start": 1400, "stop": 2100, "days": [0, 1, 1, 1, 1, 1, 0],
           "mcr": 16, "enabled": 1, "target": {"type": 1, "value": 7000}}
    d = sch._decode_schedule(row)
    assert d["sid"] == 2 and d["max_current"] == 16 and d["enabled"] is True
    assert d["energy_target_kwh"] == 7.0
    assert set(d["days"]) == {"mon", "tue", "wed", "thu", "fri"}
    assert d["days"] == ["mon", "tue", "wed", "thu", "fri"]
    assert d["start"] and d["stop"]
    assert sch._decode_schedule("not a dict") is None


# ── window GOVERNS: bound the charge by the cheap window ─────────────
@case
def test_window_jit_waits_early_in_window():
    # In the cheap window but plenty of time before the window END → JIT waits
    # (charge as late as possible within the cheap hours).
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
            C.CA_TARGET_PCT: 80, C.CA_TARGET_AUTOSTART: True,
            C.CA_WINDOW_ENABLED: True,
            C.CA_WINDOW_START: _hhmm(-1), C.CA_WINDOW_END: _hhmm(6),
            C.CA_BATTERY_KWH: 80, C.CA_CHARGE_POWER_KW: 6.8}
    ca, calls = build(opts, {"sensor.soc": FakeState("55")})
    ca._eval_target()
    assert calls == [], f"JIT should wait early in window, got {calls}"


@case
def test_window_jit_starts_when_late():
    # Window end is only minutes away and target not reached → start now.
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
            C.CA_TARGET_PCT: 80, C.CA_TARGET_AUTOSTART: True,
            C.CA_WINDOW_ENABLED: True,
            C.CA_WINDOW_START: _hhmm(-5), C.CA_WINDOW_END: _hhmm(0.15),
            C.CA_BATTERY_KWH: 80, C.CA_CHARGE_POWER_KW: 6.8}
    ca, calls = build(opts, {"sensor.soc": FakeState("55")})
    ca._eval_target()
    assert calls == [True], f"late in window should start, got {calls}"


# ── finish buffer: aim to finish BEFORE the window ends (2026-10-27 night) ──
def _night(buffer=None, end_h=3.75):
    # The 27 Oct night: 82 kWh, 6.8 kW, 46% -> 75% = 209 min of charge.
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
            C.CA_TARGET_PCT: 75, C.CA_TARGET_AUTOSTART: True,
            C.CA_WINDOW_ENABLED: True,
            C.CA_WINDOW_START: _hhmm(-1), C.CA_WINDOW_END: _hhmm(end_h),
            C.CA_BATTERY_KWH: 82, C.CA_CHARGE_POWER_KW: 6.8,
            C.CA_SOLAR_EFFICIENCY: 100}   # buffer arithmetic only; efficiency tested below
    if buffer is not None:
        opts[C.CA_WINDOW_FINISH_BUFFER] = buffer
    return build(opts, {"sensor.soc": FakeState("46")})


@case
def test_finish_buffer_default_starts_earlier():
    # 225 min to window end. Old rule (209 + 10 = 219) would still wait; the
    # default 30-min finish buffer (209 + 30 = 239) starts now.
    ca, calls = _night()
    ca._eval_target()
    assert calls == [True], f"default buffer should start with 225 min left, got {calls}"


@case
def test_finish_buffer_zero_waits():
    # Buffer 0 -> needs 209 min, 225 left -> still waits (user's choice).
    ca, calls = _night(buffer=0)
    ca._eval_target()
    assert calls == [], f"buffer 0 should wait with 225 min left, got {calls}"


@case
def test_charge_time_includes_charging_losses():
    # 17 Nov: 7.05 kW at the wall put about 6.2 kW into the battery. At the
    # default 90% the 27 Oct night needs 233 min, not 209, so buffer 0 with
    # 225 min left now starts instead of finishing late.
    ca, calls = _night(buffer=0)
    del ca._opts[C.CA_SOLAR_EFFICIENCY]
    assert ca._minutes_needed(46.0, 75.0, 0) == 233
    ca._eval_target()
    assert calls == [True], f"with losses it should start, got {calls}"


@case
def test_charge_rate_samples_the_real_power_field():
    """18 Nov: a Pulsar MAX's r_dat (charger_realtime) has no cp; the live
    power is r_sta's cp (charger_status). A night at 7.03 kW learned nothing."""
    ca, _ = _night()
    coord = ca._coordinator()
    coord.data["charger_realtime"] = {"charger_status": 18, "max_charging_current": 32}
    from datetime import datetime as _dt, timezone as _tz
    t0 = 1795000000
    ca._rate_saved_at = float("inf")            # no Store writes in this test
    orig = ca_mod.dt_util.utcnow
    try:
        for m in range(40):
            coord.data["charger_status"] = {"cp": 7.03, "en": 1200}
            ca_mod.dt_util.utcnow = lambda m=m: _dt.fromtimestamp(t0 + m * 60, _tz.utc)
            ca._sample_charge_rate()
    finally:
        ca_mod.dt_util.utcnow = orig
    assert len(ca._rate_samples) == 40, len(ca._rate_samples)
    assert ca.charge_wall_kw() == 7.03


@case
def test_live_power_checks_use_the_max_payload():
    """A MAX: r_sta has cp, r_dat doesn't. The 'is it charging' fallback and
    the Stop check used to read r_dat and always saw 0 there."""
    ca, _ = _night()
    coord = ca._coordinator()
    coord.data["charger_realtime"] = {"charger_status": 194, "max_charging_current": 32}
    coord.data["charger_status"] = {"cp": 7.04}
    assert ca._live_charge_kw() == 7.04
    assert ca._finish_still_charging() is True      # ignored the Stop
    assert ca._is_charging() is True
    coord.data["charger_status"] = {"cp": 0.0}
    assert ca._finish_still_charging() is False     # stopped
    coord.data["charger_status"] = {"cp": 0.6}      # ramp-down tail
    assert ca._finish_still_charging() is False
    coord.data["charger_status"] = {}
    coord.data["charger_realtime"] = {"cp": 6.9}    # a charger that reports it in r_dat
    assert ca._live_charge_kw() == 6.9
    coord.data["charger_realtime"] = {}
    assert ca._live_charge_kw() is None and ca._finish_still_charging() is False


@case
def test_learned_charge_power_wins_over_the_setting():
    ca, _ = _night()
    assert ca.charge_wall_kw() == 6.8
    for m in range(40):
        ca_mod.charge_rate.add_sample(ca._rate_samples, m * 60, 7.05)
    assert ca.charge_wall_kw() == 7.05
    assert abs(ca._charge_kw() - 7.05) < 1e-9     # efficiency 100 in _night


@case
def test_finish_buffer_plan_display_matches():
    # The "next charge start" estimate uses the same buffer as the start gate:
    # window end minus (209 + 30) minutes.
    ca, _ = _night(end_h=6)
    ca._opts[C.CA_WINDOW_EDGE_MARGIN] = 0   # the buffer alone (margin: see below)
    start, reason = ca._planned_start_dt(46.0, 75.0)
    end = ca_mod.charge_window.to_minutes(ca._opts[C.CA_WINDOW_END])
    end_dt = ca._next_local_minute(end)
    assert start is not None and "75%" in reason
    assert int((end_dt - start).total_seconds() // 60) == 239, (end_dt - start)
    ca._opts[C.CA_WINDOW_FINISH_BUFFER] = 60
    start2, _ = ca._planned_start_dt(46.0, 75.0)
    assert int((end_dt - start2).total_seconds() // 60) == 269


@case
def test_edge_margin_and_timing_move_the_planned_start():
    """4 Dec 2026: stops at the window end landed at 06:00:51. The edge margin
    keeps the charge inside both edges; timing picks late / middle / early."""
    ca, _ = _night(end_h=6)
    end_dt = ca._next_local_minute(ca_mod.charge_window.to_minutes(ca._opts[C.CA_WINDOW_END]))
    late, _ = ca._planned_start_dt(46.0, 75.0)              # default margin 3
    assert int((end_dt - late).total_seconds() // 60) == 239 + 3
    ca._opts[C.CA_WINDOW_EDGE_MARGIN] = 5
    late5, _ = ca._planned_start_dt(46.0, 75.0)
    assert int((end_dt - late5).total_seconds() // 60) == 239 + 5
    s_str, e_str = ca._window_edges()
    assert e_str == ca_mod.charge_window.from_minutes(
        ca_mod.charge_window.to_minutes(ca._opts[C.CA_WINDOW_END]) - 5)
    _, reason5 = ca._planned_start_dt(46.0, 75.0)
    assert reason5.endswith(f"by {e_str}"), (reason5, e_str)   # the real stop time
    ca._opts[C.CA_WINDOW_TIMING] = "early"
    early, _ = ca._planned_start_dt(46.0, 75.0)
    open_dt = ca._next_local_minute(ca_mod.charge_window.to_minutes(s_str))
    if early is not None:                                   # None = already inside the window
        assert early == open_dt or (open_dt - early).total_seconds() % 86400 == 0, (early, open_dt)
    ca._opts[C.CA_WINDOW_TIMING] = "middle"
    mid, _ = ca._planned_start_dt(46.0, 75.0)
    if mid is not None and early is not None:
        assert early < mid < late5, (early, mid, late5)


@case
def test_finish_buffer_bad_value_falls_back():
    ca, _ = _night(buffer="lots")
    assert ca._window_finish_buffer() == C.DEFAULT_WINDOW_FINISH_BUFFER_MIN
    ca._opts[C.CA_WINDOW_FINISH_BUFFER] = 999
    assert ca._window_finish_buffer() == 180
    ca._opts[C.CA_WINDOW_FINISH_BUFFER] = -5
    assert ca._window_finish_buffer() == 0


@case
def test_window_stops_when_outside_no_overrun():
    # Charging but now OUTSIDE the window with overrun OFF → stop (bounded).
    sched = {}
    orig = ca_mod.async_call_later
    ca_mod.async_call_later = lambda hass, delay, cb: (
        sched.update(delay=delay, cb=cb) or (lambda: None))
    try:
        opts = {C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                C.CA_TARGET_PCT: 80, C.CA_TARGET_AUTOSTART: True,
                C.CA_WINDOW_ENABLED: True, C.CA_WINDOW_OVERRUN: False,
                C.CA_WINDOW_START: _hhmm(2), C.CA_WINDOW_END: _hhmm(3)}
        ca, calls = build(opts, {"sensor.soc": FakeState("60")})
        ca._is_charging = lambda: True
        ca._we_started = True
        ca._eval_target()
        assert calls == [False], f"outside window should stop, got {calls}"
    finally:
        ca_mod.async_call_later = orig


@case
def test_window_overrun_keeps_charging_outside():
    # Outside the window but overrun ON → keep charging to target.
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
            C.CA_TARGET_PCT: 80, C.CA_TARGET_AUTOSTART: True,
            C.CA_WINDOW_ENABLED: True, C.CA_WINDOW_OVERRUN: True,
            C.CA_WINDOW_START: _hhmm(2), C.CA_WINDOW_END: _hhmm(3)}
    ca, calls = build(opts, {"sensor.soc": FakeState("60")})
    ca._is_charging = lambda: True
    ca._we_started = True
    ca._eval_target()
    assert calls == [], f"overrun should keep charging, got {calls}"


@case
def test_departure_jit_no_window_still_starts():
    # No window, departure set + late enough → JIT starts (unchanged path).
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
            C.CA_TARGET_PCT: 80, C.CA_DEPARTURE: _hhmm(0.2),
            C.CA_BATTERY_KWH: 80, C.CA_CHARGE_POWER_KW: 6.8}
    ca, calls = build(opts, {"sensor.soc": FakeState("55")})
    ca._eval_target()
    assert calls == [True], f"departure JIT (no window) should start, got {calls}"


# ── start-verify watchdog: re-assert an Eco-Smart-re-queued charge ───
@case
def test_start_verify_reasserts_on_eco_requeue():
    sched = {}
    orig = ca_mod.async_call_later
    ca_mod.async_call_later = lambda hass, delay, cb: (
        sched.update(delay=delay, cb=cb) or (lambda: None))
    try:
        ca, calls = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                           C.CA_TARGET_PCT: 80}, {"sensor.soc": FakeState("55")})
        ca._we_started = True
        ca._is_charging = lambda: False
        # Eco-Smart took the start back (status 18): one re-assert. (Status 2,
        # waiting for the car, must NOT be re-asserted; see test_start_watch.)
        ca._coordinator().data["charger_realtime"] = {"charger_status": 18}
        ca._is_paused = lambda: False
        ca._schedule_start_verify("test", 80.0)
        from datetime import timedelta as _td
        ca._last_coord_update = dt_util.utcnow() + _td(seconds=1)   # data newer than the start
        assert ca._starting is not None and sched.get("delay") == 12
        sched["cb"](None)                      # 12 s: could be pre-start cache, wait
        assert calls == [], f"must not re-assert at the first check, got {calls}"
        sched["cb"](None)                      # 30 s: a real take-back
        assert calls == [True], f"should re-assert start, got {calls}"
        assert ca._starting["reasserted"] is True
    finally:
        ca_mod.async_call_later = orig


@case
def test_start_verify_clears_when_charging():
    sched = {}
    orig = ca_mod.async_call_later
    ca_mod.async_call_later = lambda hass, delay, cb: (sched.update(cb=cb) or (lambda: None))
    try:
        ca, calls = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                           C.CA_TARGET_PCT: 80}, {"sensor.soc": FakeState("55")})
        ca._we_started = True
        ca._is_charging = lambda: True         # start held
        ca._schedule_start_verify("test", 80.0)
        sched["cb"](None)
        assert ca._starting is None and calls == [], f"charging → no re-assert, got {calls}"
    finally:
        ca_mod.async_call_later = orig


@case
def test_start_verify_gives_up_after_retries():
    sched = {}
    orig = ca_mod.async_call_later
    ca_mod.async_call_later = lambda hass, delay, cb: (sched.update(cb=cb) or (lambda: None))
    try:
        ca, calls = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                           C.CA_TARGET_PCT: 80}, {"sensor.soc": FakeState("55")})
        ca._we_started = True
        ca._is_charging = lambda: False
        # 28 Oct: the charger sat at status 2 (waiting for the car). Nothing may
        # be sent while it waits (a start there PAUSES a MAX session); only the
        # last check (90 s) gives up, and the give-up runs as one task.
        ca._coordinator().data["charger_realtime"] = {"charger_status": 2}
        given_up = []
        async def _abandon(code):
            given_up.append(code)
        ca._abandon_start = _abandon
        ca._schedule_start_verify("test", 80.0)
        for _ in range(4):     # checks at 12, 30, 60, 90 s
            sched["cb"](None)
        assert ca._starting is None
        assert calls == [], f"no re-assert while waiting for the car, got {calls}"
    finally:
        ca_mod.async_call_later = orig


@case
def test_start_verify_cancelled_by_finish():
    # An intentional stop (finish) must cancel a pending re-assert.
    sched = {}
    orig = ca_mod.async_call_later
    ca_mod.async_call_later = lambda hass, delay, cb: (sched.update(cb=cb) or (lambda: None))
    try:
        ca, calls = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                           C.CA_TARGET_PCT: 80}, {"sensor.soc": FakeState("80")})
        ca._we_started = True
        ca._schedule_start_verify("test", 80.0)
        assert ca._starting is not None
        ca._finish_charge(80.0, 80.0)          # stop supersedes the re-assert
        assert ca._starting is None, "finish should cancel the start-verify"
    finally:
        ca_mod.async_call_later = orig


# ── next-start estimate (display) ───────────────────────────────────
@case
def test_next_start_estimate_window_scheduled():
    # Early in the window with an energy model → a future scheduled start time.
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
            C.CA_TARGET_PCT: 80, C.CA_TARGET_AUTOSTART: True,
            C.CA_WINDOW_ENABLED: True,
            C.CA_WINDOW_START: _hhmm(-1), C.CA_WINDOW_END: _hhmm(6),
            C.CA_BATTERY_KWH: 80, C.CA_CHARGE_POWER_KW: 6.8}
    ca, _ = build(opts, {"sensor.soc": FakeState("55")})
    est = ca.next_start_estimate()
    assert est["state"] == "scheduled" and est["time"] is not None, est
    assert "by" in est["reason"], est


@case
def test_next_start_estimate_charging_and_target_and_off():
    ca, _ = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                   C.CA_TARGET_PCT: 80}, {"sensor.soc": FakeState("55")})
    ca._is_charging = lambda: True
    assert ca.next_start_estimate()["state"] == "charging"
    ca2, _ = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                    C.CA_TARGET_PCT: 80}, {"sensor.soc": FakeState("85")})
    assert ca2.next_start_estimate()["state"] == "target_reached"
    assert build({C.CA_MODE: C.MODE_OFF}, {})[0].next_start_estimate()["state"] == "off"


# ── solar-available reminder + "only when home" condition ───────────
@case
def test_solar_remind_rising_edge():
    # Surplus crossing the threshold fires once; re-arms after it clearly drops.
    opts = {C.CA_SURPLUS_SOURCE: "entity", C.CA_SURPLUS_ENTITY: "sensor.surplus"}
    ca, _ = build(opts, {"sensor.surplus": FakeState("2.0")})
    ca._rem = {C.CA_SOLAR_REMIND_KW: 1.4}
    fired = []
    ca._maybe_remind = lambda src: fired.append(src)
    ca._eval_solar_remind()                                   # 2.0 >= 1.4 → fire
    assert fired == ["solar"] and ca._solar_reminded is True
    ca._eval_solar_remind()                                   # still high → no re-fire
    assert fired == ["solar"]
    ca.hass.states._m["sensor.surplus"] = FakeState("0.5")    # below 0.7×1.4 → re-arm
    ca._eval_solar_remind()
    assert ca._solar_reminded is False
    ca.hass.states._m["sensor.surplus"] = FakeState("2.0")    # rises again, but within cooldown
    ca._eval_solar_remind()
    assert fired == ["solar"], "anti-spam cooldown blocks the immediate re-nudge"
    ca._solar_last_remind = dt_util.utcnow() - timedelta(hours=5)  # cooldown elapsed
    ca._solar_reminded = False
    ca._eval_solar_remind()
    assert fired == ["solar", "solar"], "fires again once cooldown passes"


@case
def test_home_ok_gate():
    ca, _ = build({}, {"person.me": FakeState("home")})
    ca._rem = {}
    assert ca._home_ok() is True                              # no gate set
    ca._rem = {C.CA_HOME_ENTITY: "person.me"}
    assert ca._home_ok() is True                              # home
    ca.hass.states._m["person.me"] = FakeState("not_home")
    assert ca._home_ok() is False                             # away → blocked
    ca.hass.states._m["person.me"] = FakeState("unknown")
    assert ca._home_ok() is True                              # unknown → don't suppress


@case
def test_maybe_remind_respects_home_gate():
    ca, _ = build({}, {"person.me": FakeState("not_home")})
    ca._rem = {C.CA_HOME_ENTITY: "person.me"}
    ca._plugged_in = lambda: False        # unplugged (would otherwise nudge)
    ca._arm_escalation = lambda: None     # no real timers
    ca._escalations_left = 0
    ca._maybe_remind("solar")
    assert ca._escalations_left == 0, "not home → no nudge"
    ca.hass.states._m["person.me"] = FakeState("home")
    ca._maybe_remind("solar")
    assert ca._escalations_left == ca_mod._MAX_ESCALATIONS, "home → nudge"


@case
def test_maybe_remind_cooldown_blocks_flapping():
    # A flappy presence entity (home->away->home) re-firing arrival must not
    # spam a fresh notification each time — the cooldown gates repeats.
    ca, _ = build({}, {"person.me": FakeState("home")})
    ca._rem = {C.CA_HOME_ENTITY: "person.me"}
    ca._plugged_in = lambda: False        # unplugged (would otherwise nudge)
    ca._arm_escalation = lambda: None     # no real timers
    # 1st arrival nudges
    ca._escalations_left = 0
    ca._maybe_remind("arrival")
    assert ca._escalations_left == ca_mod._MAX_ESCALATIONS, "first arrival nudges"
    assert ca._remind_last is not None
    # flapping re-arrivals within the cooldown are suppressed
    ca._escalations_left = 0
    ca._maybe_remind("arrival")
    ca._maybe_remind("arrival")
    assert ca._escalations_left == 0, "re-arrivals within cooldown suppressed"
    # a genuinely new episode past the cooldown nudges again
    ca._remind_last = dt_util.utcnow() - ca_mod._REMIND_COOLDOWN - timedelta(minutes=1)
    ca._escalations_left = 0
    ca._maybe_remind("arrival")
    assert ca._escalations_left == ca_mod._MAX_ESCALATIONS, "past cooldown nudges again"
    # seeing the car plugged in clears the cooldown so a later unplug nudges
    ca._plugged_in = lambda: True
    ca._maybe_remind("arrival")
    assert ca._remind_last is None, "plugged-in clears the cooldown"
    ca._plugged_in = lambda: False
    ca._escalations_left = 0
    ca._maybe_remind("arrival")
    assert ca._escalations_left == ca_mod._MAX_ESCALATIONS, "post-plug unplug nudges"


# ── odometer efficiency: fixed / sensor / auto ──────────────────────
@case
def test_efficiency_from_pure():
    f = ca_mod.ChargeAssistant._efficiency_from
    assert f(50, 9.0) == 18.0            # 9 kWh over 50 km -> 18 kWh/100km
    assert f(100, 18.0) == 18.0
    assert f(0, 9) is None               # no distance
    assert f(50, 0) is None              # no energy
    assert f(None, 9) is None
    assert f(50, None) is None


@case
def test_efficiency_source_default():
    # explicit choice always wins
    for choice in ("fixed", "sensor", "auto"):
        ca, _ = build({C.CA_COMMUTE_EFFICIENCY_SOURCE: choice}, {})
        assert ca._efficiency_source({}) == choice, f"explicit {choice}"
    # unset + all learn inputs present -> auto
    ca, _ = build({
        C.CA_COMMUTE_ODOMETER_ENTITY: "sensor.odo",
        C.CA_SOC_ENTITY: "sensor.soc",
        C.CA_BATTERY_KWH: 60,
    }, {})
    assert ca._efficiency_source({}) == "auto", "all inputs -> auto default"
    # backward-compat: unset source but a fixed efficiency already set -> fixed
    ca, _ = build({
        C.CA_COMMUTE_ODOMETER_ENTITY: "sensor.odo",
        C.CA_SOC_ENTITY: "sensor.soc",
        C.CA_BATTERY_KWH: 60,
        C.CA_COMMUTE_EFFICIENCY: 18,
    }, {})
    assert ca._efficiency_source({}) == "fixed", "existing fixed value -> keep fixed"
    # unset + missing an input -> fixed
    ca, _ = build({
        C.CA_COMMUTE_ODOMETER_ENTITY: "sensor.odo",
        C.CA_BATTERY_KWH: 60,
    }, {})
    assert ca._efficiency_source({}) == "fixed", "missing SOC -> fixed default"
    # fixed value falls back to 18 when unset/invalid
    ca, _ = build({}, {})
    assert ca._fixed_efficiency({}) == 18.0
    ca, _ = build({C.CA_COMMUTE_EFFICIENCY: 15.5}, {})
    assert ca._fixed_efficiency({}) == 15.5


# ── auto-resume Eco-Smart/schedule after a manual charge ────────────
@case
def test_auto_resume_when_paused_and_idle():
    ca, _ = build({C.CA_MODE: C.MODE_OFF}, {})
    ca._coordinator().data["raw_status"] = {"control_owner": "integration", "gen": 1}  # paused
    ca._is_charging = lambda: False
    ca._maybe_auto_resume(False)                  # 1st tick just arms the timer
    assert ca._auto_resume_since is not None and ca._auto_resume_last is None
    ca._auto_resume_since = dt_util.utcnow() - timedelta(minutes=5)  # delay elapsed
    ca._maybe_auto_resume(False)
    assert ca._auto_resume_last is not None, "paused+idle past the delay should resume"


@case
def test_auto_resume_skips():
    def armed(opts, gen, charging, controlling, optsroot=None):
        ca, _ = build(opts, {})
        if optsroot is not None:
            ca.entry.options = optsroot
        ca._coordinator().data["raw_status"] = {"gen": gen}
        ca._is_charging = lambda: charging
        ca._auto_resume_since = dt_util.utcnow() - timedelta(minutes=5)
        ca._maybe_auto_resume(controlling)
        return ca._auto_resume_last
    assert armed({}, 0, False, False) is None, "not paused → no resume"
    assert armed({}, 1, True, False) is None, "charging → no resume"
    assert armed({}, 1, False, True) is None, "we're the controller → no resume"
    assert armed({}, 1, False, False, optsroot={C.CA_KEY: {}, C.CA_AUTO_RESUME: False}) is None, \
        "disabled via option → no resume"


# ── #67: auto-resume must not undo a deliberate stop ────────────────
def _paused_plus(eco_mode, schedules):
    """A Pulsar Plus after a stop: control_mode 1 -> schedule_paused, idle,
    car still plugged in and wanting charge."""
    ca, _ = build({C.CA_MODE: C.MODE_OFF}, {})
    d = ca._coordinator().data
    d["raw_status"] = {"control_owner": "none", "schedule_paused": True}
    if eco_mode is not None:
        d["eco_smart"] = {"mode": eco_mode, "power_pct": 100}
    d["schedules"] = schedules
    ca._is_charging = lambda: False
    return ca


def _ticks_past_delay(ca):
    ca._maybe_auto_resume(False)                                   # arms
    if ca._auto_resume_since is not None:
        ca._auto_resume_since = dt_util.utcnow() - timedelta(minutes=5)
    ca._maybe_auto_resume(False)
    return ca._auto_resume_last is not None


@case
def test_67_no_resume_without_native_to_hand_back():
    # Both reporters: Eco-Smart disabled, no schedules, HA automations stop it.
    assert not _ticks_past_delay(_paused_plus(0, [])),         "nothing native to resume -> must not undo the stop"
    assert not _ticks_past_delay(_paused_plus(0, [{"sid": 0, "enabled": 0}])),         "disabled schedule only -> must not undo the stop"


@case
def test_67_still_resumes_for_eco_or_schedule():
    assert _ticks_past_delay(_paused_plus(2, [])), "Eco-Smart on -> hand back"
    assert _ticks_past_delay(_paused_plus(1, [])), "Full Green on -> hand back"
    assert _ticks_past_delay(_paused_plus(0, [{"sid": 0, "enabled": 1}])),         "enabled native schedule -> hand back"


@case
def test_67_deliberate_stop_holds_even_with_eco():
    ca = _paused_plus(2, [])
    ca.note_user_stop()
    assert not _ticks_past_delay(ca), "HA switch stop -> no auto-resume"
    assert ca._resume_wanted() is False, "release defaults are held too"
    ca._user_stop_at -= 12 * 3600 + 1                              # past the 12 h hold
    assert _ticks_past_delay(ca), "hold expired -> normal hand-back resumes"


@case
def test_67_hold_ends_on_new_charge_or_unplug():
    ca = _paused_plus(2, [])
    ca.note_user_stop()
    ca._is_charging = lambda: True
    ca._expire_user_stop()
    assert ca._user_stop_at is None, "a new charge ends the hold"
    ca = _paused_plus(2, [])
    ca.note_user_stop()
    ca._plugged_in = lambda: False
    ca._expire_user_stop()
    assert ca._user_stop_at is None, "unplugging ends the hold"
    ca = _paused_plus(2, [])
    ca.note_user_stop()
    ca._plugged_in = lambda: None
    ca._expire_user_stop()
    assert ca._user_stop_at is not None, "unknown plug state keeps the hold"


# ── #39 follow-up: current bounds follow the charger's own ceiling ──
@case
def test_current_bounds_use_charger_ceiling():
    ca, _ = build({}, {})
    d = ca._coordinator().data
    assert ca._current_bounds() == (6, 32), "no ceiling reported -> old 32 A"
    d["charger_realtime"] = {"max_available_current": 40}
    assert ca._current_bounds() == (6, 40), "US 40 A charger, unset max -> 40"
    ca._opts[C.CA_MAX_CURRENT] = 45
    assert ca._current_bounds() == (6, 40), "can't exceed the charger"
    ca._opts[C.CA_MAX_CURRENT] = 24
    assert ca._current_bounds() == (6, 24), "user can still narrow it"
    d["charger_realtime"] = {"max_available_current": 16}
    ca._opts[C.CA_MAX_CURRENT] = 32
    ca._opts[C.CA_MIN_CURRENT] = 20
    assert ca._current_bounds() == (16, 16), "installer limit below the min"


# ── 27 Oct overnight: adopt our stop's fallout; un-pause before restart ──
def _adopt_case(by, secs_since_stop, charging=True):
    ca, _ = build({C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc",
                   C.CA_TARGET_PCT: 75}, {"sensor.soc": FakeState("76")})
    ca._coordinator().data["raw_status"] = {"control_owner": "integration",
                                            "last_command_by": by}
    ca._is_charging = lambda: charging
    ca._we_started = False
    ca._last_own_stop = dt_util.utcnow() - timedelta(seconds=secs_since_stop)
    # A real restart: the charger was seen idle after our stop, then charging
    # again (status lag right after the stop doesn't count; test_start_watch).
    ca._seen_idle_after_own_stop = True
    ca._maybe_adopt_restart()
    return ca


@case
def test_adopts_restart_right_after_our_stop():
    ca = _adopt_case("integration", 20)   # restarted 20 s after our stop
    assert ca._we_started is True and ca._managed is True,         "our stop's fallout must be adopted so the target / window still apply"


@case
def test_never_adopts_someone_elses_start():
    ca = _adopt_case("manual", 20)        # a person / automation started it
    assert ca._we_started is False


@case
def test_adopt_only_inside_window_and_once():
    assert _adopt_case("integration", 400)._we_started is False, "too long after our stop"
    assert _adopt_case("integration", 20, charging=False)._we_started is False
    ca = _adopt_case("integration", 20)
    assert ca._we_started is True
    ca._we_started = False                 # it bounced again...
    ca._maybe_adopt_restart()
    assert ca._we_started is False, "at most once per cooldown, so no loop"


@case
def test_reassert_start_unpauses_before_starting():
    import asyncio
    ca, calls = build({C.CA_MODE: C.MODE_TARGET}, {})
    order = []
    async def _resume():
        order.append("resume")
    ca._resume_native = _resume
    ca._set_charging = lambda on: order.append(("start", on))
    asyncio.run(ca._reassert_start())
    assert order == ["resume", ("start", True)], order


# ── commute-based adaptive target ───────────────────────────────────
@case
def test_commute_avg_use_and_target():
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_BATTERY_KWH: 80, C.CA_TARGET_PCT: 80,
            C.CA_COMMUTE_ENABLED: True, C.CA_COMMUTE_RESERVE: 20,
            C.CA_COMMUTE_MARGIN: 10, C.CA_COMMUTE_COVER_DAYS: 1,
            C.CA_COMMUTE_WINDOW_DAYS: 7, C.CA_SOC_ENTITY: "sensor.soc"}
    ca, _ = build(opts, {"sensor.soc": FakeState("50")})
    now = dt_util.utcnow().timestamp()
    ca._coordinator().data["charge_log"] = [
        {"start": now - 1 * 86400, "wh": 16000},
        {"start": now - 2 * 86400, "wh": 16000},
        {"start": now - 4 * 86400, "wh": 32000},
        {"start": now - 6 * 86400, "wh": 16000},     # 80 kWh over a ~6-day span
    ]
    avg = ca._avg_daily_use_kwh()
    assert avg is not None and 12 < avg < 15, f"~13.3 kWh/day expected, got {avg}"
    t = ca._commute_target()                          # 20 + 16.7 + 10 ≈ 46.7
    assert t is not None and 42 < t < 52, t
    assert abs(ca._target_pct() - t) < 0.01, "commute target flows into _target_pct"


@case
def test_commute_target_capped_disabled_and_nodata():
    ca, _ = build({C.CA_BATTERY_KWH: 80, C.CA_TARGET_PCT: 80, C.CA_COMMUTE_ENABLED: True}, {})
    now = dt_util.utcnow().timestamp()
    ca._coordinator().data["charge_log"] = [{"start": now - 86400, "wh": 70000}]  # 70 kWh/day
    assert ca._commute_target() == 80.0, "huge use clamps to the configured cap"
    ca._opts[C.CA_COMMUTE_ENABLED] = False
    assert ca._target_pct() == 80.0, "disabled → fixed target"
    ca2, _ = build({C.CA_BATTERY_KWH: 80, C.CA_TARGET_PCT: 80, C.CA_COMMUTE_ENABLED: True}, {})
    ca2._coordinator().data["charge_log"] = []
    assert ca2._commute_target() is None and ca2._target_pct() == 80, "no data → fixed target"


class _HistState:
    """Minimal recorder-State stand-in: .state + .last_changed (datetime)."""
    def __init__(self, value, days_ago):
        from datetime import timedelta
        self.state = value
        self.last_changed = dt_util.utcnow() - timedelta(days=days_ago)


def _hist(pairs):
    # pairs: list of (days_ago, value), passed newest-first for readability;
    # the learner expects oldest-first, so reverse.
    return [_HistState(str(v), d) for d, v in sorted(pairs, key=lambda p: -p[0])]


@case
def test_commute_odometer_source_km_per_day():
    ca, _ = build({C.CA_COMMUTE_ENABLED: True}, {})
    # 1000 -> 1500 km across a 5-day span = 100 km/day
    km = ca._daily_km_from_states(_hist([(5, 1000), (3, 1200), (0, 1500)]))
    assert km is not None and 95 < km < 105, f"~100 km/day expected, got {km}"
    assert ca._daily_km_from_states([]) is None, "no history → None"
    # non-increasing / single point → None
    assert ca._daily_km_from_states(_hist([(2, 500), (0, 500)])) is None


@case
def test_commute_soc_source_drop_per_day():
    ca, _ = build({C.CA_COMMUTE_ENABLED: True}, {})
    # 80->60 (drop 20), 60->90 (charge, ignored), 90->70 (20), 70->40 (30) = 70%
    # across a 4-day span => 17.5 %/day
    pct = ca._daily_soc_drop_from_states(_hist([(4, 80), (3, 60), (2, 90), (1, 70), (0, 40)]))
    assert pct is not None and 16 < pct < 19, f"~17.5 %/day expected, got {pct}"
    # only charging (monotonic up) → no consumption → None
    assert ca._daily_soc_drop_from_states(_hist([(2, 40), (1, 60), (0, 80)])) is None


@case
def test_commute_source_dispatch_charger_default():
    # default source is "charger" → uses the live charge-log, not the cache
    ca, _ = build({C.CA_COMMUTE_ENABLED: True}, {})
    now = dt_util.utcnow().timestamp()
    ca._coordinator().data["charge_log"] = [{"start": now - 86400, "wh": 14000}]
    assert ca._learn_source(ca._active_car()) == "charger"
    assert ca._avg_daily_use_kwh() is not None, "charger source computes live"
    # switch to a history source → sync path returns the (empty) cache, not charge-log
    ca._opts[C.CA_COMMUTE_SOURCE] = "odometer"
    assert ca._avg_daily_use_kwh() is None, "history source uses cache (None until refresh)"
    ca._learned_daily_kwh = {"_default": 12.0}   # active car's per-car cache key
    assert ca._avg_daily_use_kwh() == 12.0, "history source returns the cached value"


@case
def test_projected_soc_and_days_until_reserve():
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_BATTERY_KWH: 80, C.CA_TARGET_PCT: 80,
            C.CA_COMMUTE_ENABLED: True, C.CA_COMMUTE_RESERVE: 20,
            C.CA_SOC_ENTITY: "sensor.soc"}
    ca, _ = build(opts, {"sensor.soc": FakeState("70")})
    now = dt_util.utcnow().timestamp()
    # 16 kWh/day over ~1-day span on an 80 kWh pack → 20%/day
    ca._coordinator().data["charge_log"] = [{"start": now - 86400, "wh": 16000}]
    assert abs(ca._daily_use_pct() - 20.0) < 1.0, ca._daily_use_pct()
    proj = ca._projected_soc_after_days(1.0)              # 70 − 20 = 50
    assert proj is not None and 49 < proj < 51, proj
    days = ca._days_until_reserve()                        # (70 − 20) / 20 = 2.5
    assert days is not None and 2.3 < days < 2.7, days


@case
def test_projected_soc_floors_and_none_without_inputs():
    # SOC below a full day's use floors at 0, never negative
    ca, _ = build({C.CA_BATTERY_KWH: 80, C.CA_SOC_ENTITY: "sensor.soc",
                   C.CA_COMMUTE_ENABLED: True}, {"sensor.soc": FakeState("5")})
    now = dt_util.utcnow().timestamp()
    ca._coordinator().data["charge_log"] = [{"start": now - 86400, "wh": 16000}]  # 20%/day
    assert ca._projected_soc_after_days(1.0) == 0.0, "floors at 0"
    # no SOC entity → None
    ca2, _ = build({C.CA_BATTERY_KWH: 80, C.CA_COMMUTE_ENABLED: True}, {})
    ca2._coordinator().data["charge_log"] = [{"start": now - 86400, "wh": 16000}]
    assert ca2._projected_soc_after_days(1.0) is None
    assert ca2._days_until_reserve() is None


@case
def test_multicar_active_resolution_and_per_car_targets():
    # Two cars: BYD (80 kWh, target 80) and Tesla (75 kWh, target 90), each on
    # the SOC source so their per-car cache drives a distinct commute target.
    cars = [
        {C.CA_CAR_NAME: "BYD", C.CA_SOC_ENTITY: "sensor.byd_soc",
         C.CA_BATTERY_KWH: 80, C.CA_TARGET_PCT: 80, C.CA_COMMUTE_ENABLED: True,
         C.CA_COMMUTE_SOURCE: "soc", C.CA_COMMUTE_RESERVE: 20,
         C.CA_COMMUTE_MARGIN: 10, C.CA_COMMUTE_COVER_DAYS: 1},
        {C.CA_CAR_NAME: "Tesla", C.CA_SOC_ENTITY: "sensor.tesla_soc",
         C.CA_BATTERY_KWH: 75, C.CA_TARGET_PCT: 90, C.CA_COMMUTE_ENABLED: True,
         C.CA_COMMUTE_SOURCE: "soc", C.CA_COMMUTE_RESERVE: 30,
         C.CA_COMMUTE_MARGIN: 5, C.CA_COMMUTE_COVER_DAYS: 1},
    ]
    states = {"sensor.byd_soc": FakeState("60"), "sensor.tesla_soc": FakeState("70")}
    ca, _ = build({C.CA_CARS: cars}, states)
    # per-car learned cache (kWh/day): BYD 16 (=20%/80), Tesla 15 (=20%/75)
    ca._learned_daily_kwh = {"BYD": 16.0, "Tesla": 15.0}

    byd, tesla = ca._cars()[0], ca._cars()[1]
    assert abs(ca._daily_use_pct(byd) - 20.0) < 0.1
    assert abs(ca._daily_use_pct(tesla) - 20.0) < 0.1
    # commute target = reserve + use×cover + margin, capped at the car's target
    assert abs(ca._commute_target(byd) - 50.0) < 0.1, "BYD 20+20+10"      # cap 80
    assert abs(ca._commute_target(tesla) - 55.0) < 0.1, "Tesla 30+20+5"   # cap 90
    # projected SOC reads each car's own SOC entity
    assert abs(ca._projected_soc_after_days(1.0, byd) - 40.0) < 0.1       # 60−20
    assert abs(ca._projected_soc_after_days(1.0, tesla) - 50.0) < 0.1     # 70−20

    # active car defaults to the first; CA_ACTIVE_CAR picks the other
    assert ca._active_car().get(C.CA_CAR_NAME) == "BYD"
    assert abs(ca._target_pct() - 50.0) < 0.1, "engine target = active (BYD)"
    ca._opts[C.CA_ACTIVE_CAR] = "Tesla"
    assert ca._active_car().get(C.CA_CAR_NAME) == "Tesla"
    assert abs(ca._target_pct() - 55.0) < 0.1, "engine target follows active car"


@case
def test_single_car_legacy_unchanged():
    # No CA_CARS → one legacy car ({}); reads fall straight through to top-level
    ca, _ = build({C.CA_BATTERY_KWH: 80, C.CA_TARGET_PCT: 80,
                   C.CA_SOC_ENTITY: "sensor.soc", C.CA_COMMUTE_ENABLED: True},
                  {"sensor.soc": FakeState("50")})
    assert ca._cars() == [{}] and ca._active_car() == {}
    now = dt_util.utcnow().timestamp()
    ca._coordinator().data["charge_log"] = [{"start": now - 86400, "wh": 16000}]
    assert ca._avg_daily_use_kwh() is not None, "legacy single-car still computes"
    assert ca._target_pct() <= 80.0


@case
def test_identity_guess_most_urgent_and_override():
    cars = [
        {C.CA_CAR_NAME: "BYD", C.CA_SOC_ENTITY: "sensor.byd", C.CA_BATTERY_KWH: 80,
         C.CA_COMMUTE_RESERVE: 20},
        {C.CA_CAR_NAME: "Tesla", C.CA_SOC_ENTITY: "sensor.tesla", C.CA_BATTERY_KWH: 75,
         C.CA_COMMUTE_RESERVE: 20},
    ]
    # BYD low (25%), Tesla high (80%) → BYD is the more urgent guess
    states = {"sensor.byd": FakeState("25"), "sensor.tesla": FakeState("80")}
    ca, _ = build({C.CA_CARS: cars}, states)
    assert ca._guess_active_car() == "BYD", "lowest SOC = most urgent guess"
    # confirm flips the active car, and _active_car() honours the override
    ca._set_active_car("Tesla", "user confirmed")
    assert ca._active_car().get(C.CA_CAR_NAME) == "Tesla"
    assert ca.active_vehicle_name() == "Tesla"
    # a bad name is ignored (stays on Tesla)
    ca._set_active_car("Ghost", "bogus")
    assert ca._active_car().get(C.CA_CAR_NAME) == "Tesla"


@case
def test_identity_soc_rise_wins_over_urgency():
    cars = [
        {C.CA_CAR_NAME: "BYD", C.CA_SOC_ENTITY: "sensor.byd", C.CA_BATTERY_KWH: 80},
        {C.CA_CAR_NAME: "Tesla", C.CA_SOC_ENTITY: "sensor.tesla", C.CA_BATTERY_KWH: 75},
    ]
    # BYD is lower (would be the urgency guess) but Tesla's SOC has RISEN since
    # plug-in → Tesla is the one actually charging, so it wins.
    states = {"sensor.byd": FakeState("30"), "sensor.tesla": FakeState("63")}
    ca, _ = build({C.CA_CARS: cars}, states)
    ca._plug_soc = {"BYD": 30.0, "Tesla": 60.0}     # Tesla +3, BYD +0
    assert ca._guess_active_car() == "Tesla", "SOC-rise beats urgency"


@case
def test_identity_per_tick_soc_rise_confirms_and_unplug_resets():
    cars = [
        {C.CA_CAR_NAME: "BYD", C.CA_SOC_ENTITY: "sensor.byd"},
        {C.CA_CAR_NAME: "Tesla", C.CA_SOC_ENTITY: "sensor.tesla"},
    ]
    states = {"sensor.byd": FakeState("50"), "sensor.tesla": FakeState("53")}
    ca, _ = build({C.CA_CARS: cars}, states)
    ca._plugged_was = True            # already plugged (no edge), still a guess
    ca._identity_confirmed = False
    ca._plug_soc = {"BYD": 50.0, "Tesla": 50.0}    # Tesla +3 since plug-in
    ca._maybe_identity()              # per-tick SOC-rise should confirm Tesla
    assert ca._identity_confirmed is True
    assert ca._active_car().get(C.CA_CAR_NAME) == "Tesla"
    # Unplug from an unconfirmed state resets to confident (sticky car).
    ca._identity_confirmed = False
    ca._plugged_in = lambda: False
    ca._maybe_identity()
    assert ca._identity_confirmed is True, "unplug resets identity confidence"


@case
def test_identity_single_car_is_noop():
    ca, _ = build({C.CA_BATTERY_KWH: 80, C.CA_SOC_ENTITY: "sensor.soc"},
                  {"sensor.soc": FakeState("50")})
    assert ca.active_vehicle_name() is None, "single-car: no identity"
    ca._plugged_was = False
    ca._maybe_identity()   # must not raise / prompt for a single car
    assert ca.active_vehicle_name() is None


@case
def test_recommended_plug_in_ranks_most_urgent():
    cars = [
        {C.CA_CAR_NAME: "BYD", C.CA_SOC_ENTITY: "sensor.byd", C.CA_BATTERY_KWH: 80,
         C.CA_TARGET_PCT: 80},
        {C.CA_CAR_NAME: "Tesla", C.CA_SOC_ENTITY: "sensor.tesla", C.CA_BATTERY_KWH: 75,
         C.CA_TARGET_PCT: 80},
    ]
    # Nothing on the cable → all cars are candidates. BYD 30% (deficit 50),
    # Tesla 70% (deficit 10) → recommend BYD (biggest deficit / most urgent).
    states = {"sensor.byd": FakeState("30"), "sensor.tesla": FakeState("70")}
    ca, _ = build({C.CA_CARS: cars}, states)
    ca._plugged_in = lambda: False
    assert ca.recommended_plug_in() == "BYD", "biggest deficit / most urgent first"
    detail = ca.recommended_plug_in_detail()
    assert detail["ranked"][0]["name"] == "BYD"
    assert detail["reason"] and "BYD" in detail["reason"]


@case
def test_recommended_plug_in_skips_satisfied_and_active():
    cars = [
        {C.CA_CAR_NAME: "BYD", C.CA_SOC_ENTITY: "sensor.byd", C.CA_BATTERY_KWH: 80, C.CA_TARGET_PCT: 80},
        {C.CA_CAR_NAME: "Tesla", C.CA_SOC_ENTITY: "sensor.tesla", C.CA_BATTERY_KWH: 75, C.CA_TARGET_PCT: 80},
    ]
    # Both already at/above target → nobody needs charge → None.
    ca, _ = build({C.CA_CARS: cars}, {"sensor.byd": FakeState("85"), "sensor.tesla": FakeState("90")})
    ca._plugged_in = lambda: False
    assert ca.recommended_plug_in() is None, "all satisfied → no recommendation"
    # BYD needs charge, Tesla satisfied → recommend BYD.
    ca2, _ = build({C.CA_CARS: cars}, {"sensor.byd": FakeState("40"), "sensor.tesla": FakeState("90")})
    ca2._plugged_in = lambda: False
    assert ca2.recommended_plug_in() == "BYD"
    # Active car (BYD) is on the cable → recommend the NEXT needing car (Tesla).
    ca3, _ = build({C.CA_CARS: cars}, {"sensor.byd": FakeState("30"), "sensor.tesla": FakeState("60")})
    ca3._plugged_in = lambda: True          # active defaults to first = BYD
    assert ca3.recommended_plug_in() == "Tesla", "exclude the car already plugged in"
    # single car → never recommends
    ca4, _ = build({C.CA_BATTERY_KWH: 80, C.CA_SOC_ENTITY: "sensor.b", C.CA_TARGET_PCT: 80},
                   {"sensor.b": FakeState("20")})
    assert ca4.recommended_plug_in() is None


@case
def test_feasibility_flags_when_window_too_short():
    cars = [
        {C.CA_CAR_NAME: "BYD", C.CA_SOC_ENTITY: "sensor.byd", C.CA_BATTERY_KWH: 80,
         C.CA_TARGET_PCT: 80, C.CA_CHARGE_POWER_KW: 7.0},
        {C.CA_CAR_NAME: "Tesla", C.CA_SOC_ENTITY: "sensor.tesla", C.CA_BATTERY_KWH: 75,
         C.CA_TARGET_PCT: 80, C.CA_CHARGE_POWER_KW: 7.0},
    ]
    # BYD 30→80 = 40 kWh ≈ 5.7h; Tesla 40→80 = 30 kWh ≈ 4.3h → ~10h total.
    # Cheap window 00:00–06:00 = 6h → can't do both.
    opts = {C.CA_CARS: cars, C.CA_WINDOW_ENABLED: True,
            C.CA_WINDOW_START: "00:00", C.CA_WINDOW_END: "06:00"}
    states = {"sensor.byd": FakeState("30"), "sensor.tesla": FakeState("40")}
    ca, _ = build(opts, states)
    f = ca._feasibility()
    assert f["available_hours"] == 5.9, f     # 00:03 to 05:57 with the default edge margin
    assert f["needed_hours"] > 6.0 and f["feasible"] is False, f
    assert f["feasibility_note"] and "prioritising" in f["feasibility_note"]
    # Loosen: only BYD needs a small top-up → fits in 6h → feasible
    ca2, _ = build(opts, {"sensor.byd": FakeState("75"), "sensor.tesla": FakeState("90")})
    f2 = ca2._feasibility()
    assert f2["feasible"] is True and f2["feasibility_note"] is None, f2


@case
def test_unknown_car_policy_targets():
    cars = [
        {C.CA_CAR_NAME: "BYD", C.CA_SOC_ENTITY: "sensor.byd", C.CA_BATTERY_KWH: 80, C.CA_TARGET_PCT: 90},
        {C.CA_CAR_NAME: "Tesla", C.CA_SOC_ENTITY: "sensor.tesla", C.CA_BATTERY_KWH: 75, C.CA_TARGET_PCT: 60},
    ]
    states = {"sensor.byd": FakeState("50"), "sensor.tesla": FakeState("50")}
    # Conservative (default): while the plugged car is a guess, cap at the lowest
    # target (60) — never over-charge an unknown car. Confirmed → full target (90).
    ca, _ = build({C.CA_CARS: cars}, states)
    ca._identity_confirmed = False
    assert ca._uncertain() is True
    assert ca._target_pct() == 60.0, "conservative caps at the lowest target"
    ca._identity_confirmed = True
    assert ca._target_pct() == 90.0, "confirmed → active car's full target"
    # Ask: target = current SOC → no deficit → won't auto-start until confirmed.
    ca2, _ = build({C.CA_CARS: cars, C.CA_UNKNOWN_CAR: "ask"}, states)
    ca2._identity_confirmed = False
    assert ca2._target_pct() == 50.0, "ask holds at current SOC until confirmed"
    # Assume: act on the best guess immediately (active car's full target).
    ca3, _ = build({C.CA_CARS: cars, C.CA_UNKNOWN_CAR: "assume_last"}, states)
    ca3._identity_confirmed = False
    assert ca3._target_pct() == 90.0, "assume → the guessed car's target"


# ── commute hierarchy: sensor can never disagree with enforcement ────
def _commute_opts(global_on, cars):
    return {
        C.CA_TARGET_PCT: 80, C.CA_COMMUTE_ENABLED: global_on,
        C.CA_COMMUTE_RESERVE: 40, C.CA_COMMUTE_MARGIN: 10, C.CA_COMMUTE_COVER_DAYS: 1,
        C.CA_CARS: cars,
    }


@case
def test_commute_single_car_global_authoritative():
    # Single car carrying a LEAKED per-car commute_enabled:false (the add-on car
    # editor stamps it) must NOT shadow the user's global commute:true.
    opts = _commute_opts(True, [{C.CA_CAR_NAME: "BYD", C.CA_COMMUTE_ENABLED: False}])
    ca, _ = build(opts, {})
    ca._daily_use_pct = lambda car: 1.0        # target = 40 + 1*1 + 10 = 51
    car = ca._active_car()
    assert ca._commute_enabled(car) is True    # global wins for a single car
    assert ca._commute_target(car) == 51.0     # sensor shows it
    assert ca._target_pct() == 51.0            # and it's actually enforced


@case
def test_commute_disabled_sensor_none_no_phantom():
    opts = _commute_opts(False, [{C.CA_CAR_NAME: "BYD"}])
    ca, _ = build(opts, {})
    ca._daily_use_pct = lambda car: 5.0
    car = ca._active_car()
    assert ca._commute_enabled(car) is False
    assert ca._commute_target(car) is None     # no phantom sensor value
    assert ca._target_pct() == 80.0            # fixed target enforced


@case
def test_commute_multicar_per_car_optout_honored():
    cars = [{C.CA_CAR_NAME: "A"}, {C.CA_CAR_NAME: "B", C.CA_COMMUTE_ENABLED: False}]
    ca, _ = build(_commute_opts(True, cars), {})
    ca._daily_use_pct = lambda car: 1.0
    a, b = ca._cars()[0], ca._cars()[1]
    assert ca._commute_enabled(a) is True and ca._commute_target(a) == 51.0   # inherits global
    assert ca._commute_enabled(b) is False and ca._commute_target(b) is None  # explicit opt-out


# ── smart+solar solar-availability hysteresis + debounce (no flapping) ──
@case
def test_smart_solar_solar_hysteresis_debounce():
    ca, _ = build({C.CA_SURPLUS_START: 1.4, C.CA_SURPLUS_STOP: 0.5,
                   C.CA_SURPLUS_DEBOUNCE: 3}, {})
    ca._surplus_since = None
    ca._deficit_since = None
    # Above start but debounce not elapsed → don't start yet (arms timer).
    ca._surplus_value = lambda: 2.0
    assert ca._solar_should_charge(False) is False
    assert ca._solar_should_charge(False) is False
    # Debounce elapsed → start.
    ca._surplus_since = dt_util.utcnow() - timedelta(minutes=4)
    assert ca._solar_should_charge(False) is True
    # Once on, dead-band (between stop 0.5 and start 1.4) holds ON — no flap.
    ca._surplus_value = lambda: 1.0
    assert ca._solar_should_charge(True) is True
    # At/below stop but debounce not elapsed → stays on (arms deficit timer).
    ca._surplus_value = lambda: 0.4
    ca._surplus_since = None
    ca._deficit_since = None
    assert ca._solar_should_charge(True) is True
    ca._deficit_since = dt_util.utcnow() - timedelta(minutes=4)
    assert ca._solar_should_charge(True) is False
    # Unknown surplus keeps the current state either way.
    ca._surplus_value = lambda: None
    assert ca._solar_should_charge(True) is True
    assert ca._solar_should_charge(False) is False


# ── capability-aware solar: native Eco-Smart vs HA emulation ────────
def _with_eco(ca, mode=0, power_pct=100):
    """Give the assistant's FakeCoord a native Eco-Smart block (charger exposes
    g_ecos), so `_eco_smart_supported()` reports True."""
    ca._coordinator().data["eco_smart"] = {"mode": mode, "power_pct": power_pct}
    return ca


def _spy_eco(ca):
    """Record the eco target `_ensure_eco_mode` is asked for (the coro it would
    return is irrelevant here — FakeHass.async_create_task swallows it)."""
    recorded = []
    ca._ensure_eco_mode = lambda target: recorded.append(target)
    return recorded


@case
def test_solar_native_defers_to_full_green():
    # Charger HAS Eco-Smart + use_native default → defer: request Full Green (1),
    # and DON'T drive start/stop from HA.
    opts = {C.CA_MODE: C.MODE_SOLAR, C.CA_SURPLUS_SOURCE: "entity",
            C.CA_SURPLUS_ENTITY: "sensor.surplus", C.CA_SURPLUS_START: 1.0,
            C.CA_SURPLUS_DEBOUNCE: 0}
    ca, calls = build(opts, {"sensor.surplus": FakeState("2000")})
    _with_eco(ca, mode=0)
    rec = _spy_eco(ca)
    ca._eval_solar()
    assert calls == [], f"native solar must not start/stop from HA, got {calls}"
    assert rec == [1], f"should request Full Green (1), got {rec}"


@case
def test_smart_solar_native_defers_to_eco_smart():
    # Charger HAS Eco-Smart + use_native default → defer: request Eco Smart (2),
    # no HA start/stop.
    opts = {C.CA_MODE: C.MODE_SMART_SOLAR, C.CA_SOC_ENTITY: "sensor.soc",
            C.CA_TARGET_PCT: 80, C.CA_SURPLUS_SOURCE: "entity",
            C.CA_SURPLUS_ENTITY: "sensor.surplus", C.CA_SURPLUS_START: 1.0,
            C.CA_SURPLUS_DEBOUNCE: 0}
    ca, calls = build(opts, {"sensor.soc": FakeState("50"), "sensor.surplus": FakeState("2000")})
    _with_eco(ca, mode=0)
    rec = _spy_eco(ca)
    ca._eval_smart_solar()
    assert calls == [], f"native smart+solar must not start/stop from HA, got {calls}"
    assert rec == [2], f"should request Eco Smart (2), got {rec}"


@case
def test_solar_use_native_false_falls_through_to_emulate():
    # Eco-Smart supported but the user opted OUT → emulate (HA drives the start).
    opts = {C.CA_MODE: C.MODE_SOLAR, C.CA_SOLAR_USE_NATIVE: False,
            C.CA_SURPLUS_SOURCE: "entity", C.CA_SURPLUS_ENTITY: "sensor.surplus",
            C.CA_SURPLUS_START: 1.0, C.CA_SURPLUS_DEBOUNCE: 0}
    ca, calls = build(opts, {"sensor.surplus": FakeState("2000")})
    _with_eco(ca, mode=1)
    rec = _spy_eco(ca)
    ca._eval_solar()
    assert calls == [True], f"opt-out should emulate (start), got {calls}"
    assert rec == [], f"opt-out must not touch native eco, got {rec}"


@case
def test_solar_no_eco_support_emulates():
    # No eco_smart data (charger lacks g_ecos) + use_native True → emulate.
    opts = {C.CA_MODE: C.MODE_SOLAR, C.CA_SURPLUS_SOURCE: "entity",
            C.CA_SURPLUS_ENTITY: "sensor.surplus", C.CA_SURPLUS_START: 1.0,
            C.CA_SURPLUS_DEBOUNCE: 0}
    ca, calls = build(opts, {"sensor.surplus": FakeState("2000")})
    rec = _spy_eco(ca)                    # no _with_eco → unsupported
    assert ca._eco_smart_supported() is False
    ca._eval_solar()
    assert calls == [True], f"no native → emulate (start), got {calls}"
    assert rec == [], f"no native → no eco write, got {rec}"


@case
def test_ensure_eco_mode_noops_when_already_at_target():
    import asyncio
    import json as _json
    sent = []

    class _Client:
        async def bapi(self, met, par=None, wait_ms=None):
            sent.append((met, par))

    ca, _ = build({}, {})
    coord = ca._coordinator()
    coord.data["eco_smart"] = {"mode": 2, "power_pct": 90}
    coord.client = _Client()
    asyncio.run(ca._ensure_eco_mode(2))
    assert sent == [], "already at target → no s_ecos write"
    asyncio.run(ca._ensure_eco_mode(1))
    assert len(sent) == 1 and sent[0][0] == "s_ecos", sent
    payload = _json.loads(sent[0][1])
    assert payload["esm"] == 1 and payload["ese"] == 1 and payload["esp"] == 90, payload
    # Disabling (0) → ese 0.
    asyncio.run(ca._ensure_eco_mode(0))
    assert _json.loads(sent[-1][1])["ese"] == 0, sent


# ── resume-to-a-specific-Eco-Smart-mode preference (post managed charge) ──
def _async_noop():
    async def _n():
        return None
    return _n


def _async_spy(recorded):
    async def _s(target):
        recorded.append(target)
    return _s


@case
def test_resume_restores_specific_eco_mode():
    import asyncio
    ca, _ = build({C.CA_RESUME_ECO_MODE: "full_green"}, {})
    _with_eco(ca, mode=0)                       # charger exposes native Eco-Smart
    ca._resume_native = _async_noop()           # isolate the mode-restore step
    rec = []
    ca._ensure_eco_mode = _async_spy(rec)
    asyncio.run(ca._resume_and_restore_eco())
    assert rec == [1], f"full_green should restore Eco mode 1, got {rec}"
    # eco_smart → 2, disabled → 0.
    for opt, want in (("eco_smart", 2), ("disabled", 0)):
        ca2, _ = build({C.CA_RESUME_ECO_MODE: opt}, {})
        _with_eco(ca2, mode=1)
        ca2._resume_native = _async_noop()
        rec2 = []
        ca2._ensure_eco_mode = _async_spy(rec2)
        asyncio.run(ca2._resume_and_restore_eco())
        assert rec2 == [want], f"{opt} should restore {want}, got {rec2}"


@case
def test_resume_keep_or_absent_leaves_eco_untouched():
    import asyncio
    for opts in ({C.CA_RESUME_ECO_MODE: "keep"}, {}):
        ca, _ = build(opts, {})
        _with_eco(ca, mode=2)                   # eco supported, but "keep" → no-op
        ca._resume_native = _async_noop()
        rec = []
        ca._ensure_eco_mode = _async_spy(rec)
        asyncio.run(ca._resume_and_restore_eco())
        assert rec == [], f"keep/absent must not touch eco (behaviour unchanged), got {rec}"


@case
def test_resume_specific_mode_noop_without_eco_support():
    import asyncio
    ca, _ = build({C.CA_RESUME_ECO_MODE: "disabled"}, {})
    # No _with_eco → _eco_smart_supported() is False → nothing to restore.
    ca._resume_native = _async_noop()
    rec = []
    ca._ensure_eco_mode = _async_spy(rec)
    asyncio.run(ca._resume_and_restore_eco())
    assert rec == [], f"no native eco → nothing to restore, got {rec}"



# ── one-off battery balance (Balance tonight / now, manual_balance) ──
def _balance_ca(soc, mode, charging=False, window_now=False):
    """Target mode at 80 %, skip nights above 70 %, periodic balance OFF, and a
    cheap window that does (window_now) or doesn't contain the test clock."""
    now = dt_util.now()
    if window_now:
        start, end = now - timedelta(hours=1), now + timedelta(hours=2)
    else:
        start, end = now + timedelta(hours=2), now + timedelta(hours=3)
    opts = {C.CA_MODE: C.MODE_TARGET, C.CA_SOC_ENTITY: "sensor.soc", C.CA_TARGET_PCT: 80,
            C.CA_TARGET_AUTOSTART: True, C.CA_WINDOW_ENABLED: True,
            C.CA_WINDOW_START: start.strftime("%H:%M"), C.CA_WINDOW_END: end.strftime("%H:%M"),
            C.CA_SKIP_NIGHT_ABOVE: 70, C.CA_WINDOW_EDGE_MARGIN: 0}
    ca, calls = build(opts, {"sensor.soc": FakeState(str(soc))})
    ca._is_charging = lambda: charging
    if mode:
        ca._manual_balance = {"mode": mode, "requested": now.date().isoformat()}
    return ca, calls


@case
def test_balance_request_lifts_tonight_to_100_even_with_balance_off():
    ca, _ = _balance_ca(57, "tonight")
    target, source = ca._resolve_target(plan=False)
    assert (target, source) == (100.0, "balance"), (target, source)
    # Without the request the night-skip / 80 % rules apply as before.
    ca, _ = _balance_ca(57, None)
    assert ca._resolve_target(plan=False)[1] != "balance"


@case
def test_balance_now_starts_outside_the_window():
    ca, calls = _balance_ca(57, "now")
    d = ca._window_decision(57, 100)
    assert d["allow_charge"] and d["reason"] == "balance_now", d
    ca._eval_target()
    assert calls == [True], calls


@case
def test_balance_tonight_waits_for_the_window_then_runs_past_it():
    ca, calls = _balance_ca(57, "tonight")
    ca._eval_target()
    assert calls == [], f"must not start before the cheap window: {calls}"
    # Already charging (started in the window) and now past it: keep going.
    ca, calls = _balance_ca(90, "tonight", charging=True)
    ca._we_started = True
    d = ca._window_decision(90, 100)
    assert d["allow_charge"] and d["reason"] == "overrun_to_target", d
    ca._eval_target()
    assert calls == [], f"must not stop a balance past the window: {calls}"


@case
def test_balance_tonight_starts_in_the_window():
    ca, calls = _balance_ca(57, "tonight", window_now=True)
    ca._eval_target()
    assert calls == [True], calls


@case
def test_balance_request_completes_and_records_the_balance():
    ca, _ = _balance_ca(100, "tonight")
    ca._note_balance_reached(100.0)
    assert ca._manual_balance is None
    assert ca._last_balance == dt_util.now().date().isoformat()
    ca, _ = _balance_ca(99, "tonight")
    ca._note_balance_reached(99.0)
    assert ca._manual_balance is not None, "99 % is not a balance"


@case
def test_balance_request_expires():
    ca, _ = _balance_ca(57, None)
    old = (dt_util.now() - timedelta(days=3)).date().isoformat()
    ca._manual_balance = {"mode": "tonight", "requested": old}
    assert not ca._manual_balance_active() and ca._manual_balance is None
    assert ca._resolve_target(plan=False)[1] != "balance"


class _FakeStore:
    def __init__(self, data):
        self.data, self.saved = data, []
    async def async_load(self):
        return self.data
    async def async_save(self, d):
        self.saved.append(d); self.data = d


@case
def test_stale_copy_cannot_roll_back_a_finished_balance():
    import asyncio
    # The store already says: balanced on the 9th, no request pending.
    store = _FakeStore({"last_balance": "2026-12-09", "manual_balance": None})
    ca, _ = _balance_ca(77, None)
    ca._balance_store = store
    ca._last_balance = "2026-11-14"
    ca._manual_balance = {"mode": "tonight", "requested": "2026-12-08"}
    asyncio.run(ca._save_balance_state())
    assert store.data["last_balance"] == "2026-12-09", store.data
    assert store.data["manual_balance"] is None, store.data
    assert ca._manual_balance is None   # in memory too, so tonight isn't a balance night


@case
def test_stopped_copy_never_writes():
    import asyncio
    store = _FakeStore({"last_balance": "2026-12-09"})
    ca, _ = _balance_ca(77, None)
    ca._balance_store = store
    ca._stopped = True
    asyncio.run(ca._save_balance_state())
    assert store.saved == []


@case
def test_car_finished_balance_is_forgotten_so_solar_is_not_stopped():
    """10 to 11 Dec 2026: the balance reached 100% and the car stopped itself,
    so our stop never ran and the charge stayed 'ours'. Next day Eco-Smart
    started a solar charge and the cheap-window rule stopped it twice."""
    ca, calls = _balance_ca(100, None)
    ca._we_started = True
    ca._target_pct = lambda: 100.0
    ca._eval_target()                       # not charging, at target: forget it
    assert not ca._we_started and calls == [], calls
    # Next day, outside the window: the charger's own solar charge runs.
    ca._target_pct = lambda: 86.0
    ca._read_float = lambda eid: 77.0
    ca._is_charging = lambda: True
    ca._eval_target()
    assert calls == [], f"a charge we didn't start must not be stopped: {calls}"


@case
def test_unplug_forgets_our_charge():
    ca, calls = _balance_ca(60, None)
    ca._we_started = True
    ca._plugged_in = lambda: False
    ca._eval_target()
    assert not ca._we_started


@case
def test_our_paused_charge_below_target_is_still_ours():
    """The car pausing mid-charge (below target, still plugged) is not the end."""
    ca, _ = _balance_ca(60, None)
    ca._we_started = True
    ca._target_pct = lambda: 86.0
    ca._eval_target()
    assert ca._we_started


@case
def test_solar_cap_hold_is_saved_and_restored():
    """12 Dec 2026: HA restarted while holding at the 90% cap; the hold was
    only in memory, so nothing handed back to solar afterwards."""
    import asyncio
    store = _FakeStore({})
    ca, _ = _cap_ca(91)
    ca._balance_store = store
    ca._eval_target()                       # charger's own solar at the cap: pause + hold
    assert ca._cap_hold
    asyncio.run(asyncio.sleep(0))
    asyncio.run(ca._save_balance_state())
    assert store.data.get("cap_hold") is True, store.data


@case
def test_floor_start_survives_the_gap_before_the_charger_reports_charging():
    """15 Dec 2026 18:38: the floor countdown fired and sent the start, a tick
    ran before the charger reported charging and dropped the floor flag, and
    the next tick's window rule stopped our floor charge at 18:39."""
    ca, calls = _floor_ca(48)
    ca._floor_charging, ca._floor_charge_to = True, 50.0
    ca._we_started = True
    ca._grace_pending = None
    ca._starting = {"reason": "below the 50% floor", "target": 50.0, "check": 0,
                    "reasserted": False}
    ca._eval_target()                         # gap: start sent, not charging yet
    assert ca._floor_charging, "the floor start was forgotten mid-start"
    ca._is_charging = lambda: True            # the charger now reports charging
    ca._eval_target()
    assert False not in calls, f"our floor charge was stopped: {calls}"


@case
def test_stop_long_after_the_window_does_not_say_it_just_ended():
    ca, _ = _balance_ca(48, None)              # window 2-3 h from now: long ended
    msg = ca._window_end_message(48, 78)
    assert msg.startswith("Stopped a charge outside your cheap window at 48%"), msg
    assert "Cheap window ended" not in msg


# ── car use: normal / home more / away (usage_mode) ──────────────────
def _use_ca(soc, use, **extra):
    """Target mode, commute on (reserve 60, margin 5, 20 %/day use), window
    not containing the clock, no night skip."""
    ca, calls = _balance_ca(soc, None)
    ca._opts.pop(C.CA_SKIP_NIGHT_ABOVE, None)
    ca._opts.update({C.CA_COMMUTE_ENABLED: True, C.CA_COMMUTE_RESERVE: 60,
                     C.CA_COMMUTE_MARGIN: 5, C.CA_TARGET_PCT: 100, **extra})
    ca._daily_use_pct = lambda car: 20.0
    ca._usage = None if use == "normal" else {"mode": use, "until": None}
    return ca, calls


@case
def test_car_use_home_lowers_the_commute_reserve():
    ca, _ = _use_ca(50, "normal")
    assert ca._resolve_target(plan=False) == (85.0, "commute")
    ca, _ = _use_ca(50, "home")
    assert ca._resolve_target(plan=False) == (55.0, "commute")       # 30 + 20 + 5
    ca, _ = _use_ca(50, "home", **{C.CA_HOME_RESERVE: 40})
    assert ca._resolve_target(plan=False) == (65.0, "commute")


@case
def test_car_use_away_holds_the_car_where_it_is_and_never_starts():
    ca, calls = _use_ca(60, "away")
    assert ca._resolve_target(plan=False) == (60.0, "away")
    ca._eval_target()
    assert calls == [], calls
    ca, _ = _use_ca(90, "away")                                       # above target: unchanged
    assert ca._resolve_target(plan=False) == (85.0, "commute")


@case
def test_car_use_away_skips_the_periodic_balance_but_not_a_requested_one():
    ca, _ = _use_ca(25, "away", **{C.CA_BALANCE_ENABLED: True, C.CA_BALANCE_TARGET_PCT: 100})
    ca._last_balance = "2026-01-01"
    assert not ca._balance_night(ca._active_car())
    assert ca._resolve_target(plan=False)[1] == "away"
    ca._manual_balance = {"mode": "tonight", "requested": dt_util.now().date().isoformat()}
    assert ca._resolve_target(plan=False) == (100.0, "balance")


@case
def test_car_use_away_drops_the_floor_but_keeps_the_critical_level():
    ca, calls = _floor_ca(40)
    ca._usage = {"mode": "away", "until": None}
    ca._eval_target()
    assert calls == [] and not ca._floor_charging, calls
    ca, calls = _floor_ca(20)
    ca._opts[C.CA_CRITICAL_PCT] = 25
    ca._usage = {"mode": "away", "until": None}
    ca._eval_target()
    assert calls == [True] and ca._floor_charge_to == 25.0, (calls, ca._floor_charge_to)


@case
def test_car_use_home_caps_the_floor_at_the_home_reserve():
    ca, calls = _floor_ca(40)
    ca._usage = {"mode": "home", "until": None}
    ca._eval_target()
    assert calls == [] and not ca._floor_charging, calls             # 40 >= 30
    ca, calls = _floor_ca(25)
    ca._usage = {"mode": "home", "until": None}
    ca._eval_target()
    assert calls == [True] and ca._floor_charge_to == 30.0, (calls, ca._floor_charge_to)


@case
def test_car_use_ends_after_its_until_day():
    sent = []
    orig = ca_mod.async_dispatcher_send
    ca_mod.async_dispatcher_send = lambda hass, sig: sent.append(sig)
    try:
        ca, _ = _use_ca(50, "home")
        yesterday = (dt_util.now().date() - timedelta(days=1)).isoformat()
        ca._usage = {"mode": "home", "until": yesterday}
        assert ca.car_use() == "normal" and ca._usage is None
        assert sent == ["wallbox_gateway_car_use_e1"], sent
        ca._usage = {"mode": "home", "until": (dt_util.now().date() + timedelta(days=1)).isoformat()}
        assert ca.car_use() == "home"                                  # tomorrow: still on
    finally:
        ca_mod.async_dispatcher_send = orig


@case
def test_car_use_away_keeps_plug_in_reminders_quiet():
    import asyncio
    ca, _ = _use_ca(50, "away")
    ca._rem = None     # a reminder that got past the guard would fail on this
    ca._last_result = "untouched"
    asyncio.run(ca._send_notification("nightly"))
    assert ca._last_result == "untouched"



@case
def test_car_use_home_counts_the_car_home_by_day_in_the_solar_plan():
    from wallbox_gateway.solar_planner import SolarPlanner
    ca, _ = _use_ca(50, "home", **{C.CA_SOLAR_FLOOR_PCT: 50})
    p = object.__new__(SolarPlanner)
    p._ca, p._home, p._opts = ca, {}, (lambda: ca._opts)
    noon = dt_util.now().replace(hour=12, minute=0)
    assert p._home_chance(noon.date(), 14)(noon) == 1.0
    assert p._floor_pct() == 30.0
    ca._usage = None
    assert p._home_chance(noon.date(), 14)(noon) is None     # no history yet
    assert p._floor_pct() == 50



@case
def test_car_use_away_never_stops_a_charge_it_did_not_start():
    stops = []
    ca, _ = _use_ca(60, "away")
    ca._finish_charge = lambda soc, target: stops.append((soc, target))
    ca._is_charging = lambda: True          # free solar / the user's own charge
    ca._we_started = False
    ca._eval_target()
    assert stops == [], stops
    ca, _ = _use_ca(60, "normal", **{C.CA_TARGET_PCT: 55, C.CA_COMMUTE_ENABLED: False})
    ca._finish_charge = lambda soc, target: stops.append((soc, target))
    ca._is_charging = lambda: True          # normal hard cap still stops it
    ca._we_started = False
    ca._eval_target()
    assert stops == [(60.0, 55.0)], stops


@case
def test_car_use_home_or_away_lets_a_topup_wait_for_the_cheap_window():
    class _Learned:
        def mode(self):
            return "on"
        def night_target(self, r):
            return r
        def usage_chance(self, t):
            return 0.0                       # learned: commuter, out every morning
    ca, _ = _use_ca(40, "normal", **{C.CA_TOPUP_WAIT_CHEAP: True, C.CA_WINDOW_ENABLED: True})
    ca._planner = _Learned()
    ca._mins_to_window = lambda: 300
    assert not ca._topup_waits_for_window()
    for use in ("home", "away"):
        ca._usage = {"mode": use, "until": None}
        ca._topup_wait_noted = None
        assert ca._topup_waits_for_window(), use


@case
def test_car_use_past_until_is_a_validation_error():
    import asyncio
    from homeassistant.exceptions import ServiceValidationError
    ca, _ = _use_ca(50, "normal")
    try:
        asyncio.run(ca.async_set_car_use("home", "2020-01-01"))
    except ServiceValidationError:
        pass
    else:
        raise AssertionError("a past until date was accepted")



@case
def test_car_use_set_over_an_expiring_until_sends_one_message():
    """An "until" that has just ended is replaced, not announced first: one
    notification for the new mode, not "back to Normal" plus the new mode."""
    import asyncio
    ca, _ = _use_ca(50, "normal")
    ca._usage = {"mode": "home", "until": "2020-01-01"}       # long expired
    msgs = []
    async def fake_send(source, message_override=None, action_set=None):
        msgs.append(message_override)
    async def nothing(*a, **k):
        return None
    ca._send_notification = fake_send
    ca._save_balance_state = nothing
    ca._replan = nothing
    created = []
    ca.hass.async_create_task = lambda coro: (created.append(coro), coro.close())
    real = ca_mod.async_dispatcher_send
    ca_mod.async_dispatcher_send = lambda *a, **k: None
    try:
        asyncio.run(ca.async_set_car_use("away"))
    finally:
        ca_mod.async_dispatcher_send = real
    assert len(msgs) == 1 and "Normal" not in msgs[0].split(":")[0], msgs
    assert created == [], "expiry side effects ran"
    assert ca.car_use() == "away"


class _Presence:
    def __init__(self, days, source="location"):
        self._d, self._s = days, source
    def mode(self):
        return "on"
    def night_target(self, r):
        return r
    def presence(self):
        return self._d, self._s


def _commuter_home_lately():
    """3 commuter weeks (out Mon-Fri 07:30-19:00), then the last two weekdays
    before today at home."""
    out = [1] * 15 + [0] * 23 + [1] * 10
    home = [1] * 48
    today = dt_util.now().date()
    days = {}
    for back in range(1, 40):
        d = today - timedelta(days=back)
        days[d.isoformat()] = home if d.weekday() >= 5 else out
    for back in range(0, 6):   # home 5 days in a row (and today so far): 3 past the usual weekend
        days[(today - timedelta(days=back)).isoformat()] = home
    return days


@case
def test_every_notification_tap_opens_a_page():
    import asyncio
    sent = []

    class _Services:
        async def async_call(self, domain, service, data, blocking=False, return_response=False):
            sent.append(data)

    ca, _ = _use_ca(50, "normal")
    ca._opts[C.CA_NOTIFY_SERVICE] = "notify.phone"
    ca.hass.services = _Services()
    ca._tap_target = lambda user_path=None, admin=True: user_path or (
        "/local_wallbox_gateway" if admin else "/config/devices/device/d1")
    async def owner_admin(svc):
        return svc != "notify.partner"
    ca._owner_is_admin = owner_admin
    asyncio.run(ca._send_notification("target", message_override="hi",
                                      action_set="car_use:home:normal"))
    d = sent[-1]["data"]
    assert d["clickAction"] == d["url"] == "/local_wallbox_gateway", d
    assert d["actions"][0]["title"] == "Switch"
    asyncio.run(ca._send_notification("balance", message_override="plain"))
    assert sent[-1]["data"] == {"clickAction": "/local_wallbox_gateway",
                                "url": "/local_wallbox_gateway"}, sent[-1]


@case
def test_tap_target_per_phone_non_admin_gets_device_page():
    """App panels are admin-only: a partner's (non-admin) phone gets the
    device page, and its target never leaks into the admin's payload."""
    import asyncio
    sent = []

    class _Services:
        async def async_call(self, domain, service, data, blocking=False, return_response=False):
            sent.append((service, data))

    ca, _ = _use_ca(50, "normal")
    ca._opts[C.CA_NOTIFY_SERVICE] = "notify.partner, notify.phone"
    ca.hass.services = _Services()
    ca._tap_target = lambda user_path=None, admin=True: user_path or (
        "/local_wallbox_gateway" if admin else "/config/devices/device/d1")
    async def owner_admin(svc):
        return svc != "notify.partner"
    ca._owner_is_admin = owner_admin
    asyncio.run(ca._send_notification("target", message_override="hi",
                                      action_set="car_use:home:normal"))
    by = dict(sent)
    assert by["partner"]["data"]["clickAction"] == "/config/devices/device/d1", by
    assert by["phone"]["data"]["clickAction"] == "/local_wallbox_gateway", by
    assert by["phone"]["data"]["url"] == "/local_wallbox_gateway", by
    assert by["partner"]["data"]["actions"][0]["title"] == "Switch"


@case
def test_owner_is_admin_reads_the_mobile_app_user():
    import asyncio
    from types import SimpleNamespace as NS
    ca, _ = _use_ca(50, "normal")
    users = {"u1": NS(is_admin=False), "u2": NS(is_admin=True)}
    async def get_user(uid):
        return users.get(uid)
    entries = [NS(data={"device_name": "Partner Phone", "user_id": "u1"}),
               NS(data={"device_name": "Main Phone", "user_id": "u2"})]
    ca.hass.auth = NS(async_get_user=get_user)
    ca.hass.config_entries = NS(async_entries=lambda domain: entries if domain == "mobile_app" else [])
    run = lambda s: asyncio.run(ca._owner_is_admin(s))
    assert run("notify.mobile_app_partner_phone") is False
    assert run("notify.mobile_app_main_phone") is True
    assert run("notify.mobile_app_unknown") is True      # can't tell: app panel
    assert run("notify.telegram") is True                # not a companion app


@case
def test_car_use_suggestion_with_switch_buttons_once_per_cooldown():
    import asyncio
    ca, _ = _use_ca(50, "normal")
    ca._planner = _Presence(_commuter_home_lately())
    sent = []
    async def fake_send(source, message_override=None, action_set=None):
        sent.append((message_override, action_set))
    async def no_save():
        return None
    ca._send_notification = fake_send
    ca._save_balance_state = no_save
    ca._opts[C.CA_NOTIFY_SERVICE] = "notify.phone"
    asyncio.run(ca._check_routine())
    assert len(sent) == 1 and sent[0][1] == "car_use:normal:home", sent
    assert "Switch Car use to Home more?" in sent[0][0], sent
    asyncio.run(ca._check_routine())                 # same day: cooldown
    assert len(sent) == 1, sent
    ca._opts[C.CA_CAR_USE_SUGGEST] = False           # turned off
    ca._use_suggested = None
    asyncio.run(ca._check_routine())
    assert len(sent) == 1, sent


@case
def test_car_use_suggestion_tap_switches_only_this_gateway():
    ca, _ = _use_ca(50, "normal")
    got = []
    async def fake_set(mode, until=None):
        got.append(mode)
    ca.async_set_car_use = fake_set
    ran = []
    ca.hass.async_create_task = lambda coro: (ran.append(1), asyncio_run(coro))
    class Ev:
        def __init__(self, a):
            self.data = {"action": a}
    ca._on_use_action(Ev("WB_CA_USE|e1|normal|home"))
    ca._on_use_action(Ev("WB_CA_USE|other|normal|away"))   # another gateway's button
    ca._on_use_action(Ev("WB_CA_USE|e1|normal|no"))        # Not now
    ca._on_use_action(Ev("WB_CA_USE|e1|away|normal"))      # stale: made in another mode
    ca._on_use_action(Ev("WB_CA_START"))
    assert got == ["home"], got


@case
def test_home_more_stops_assuming_home_after_3h_out_or_unplugged_today():
    from wallbox_gateway.solar_planner import SolarPlanner
    ca, _ = _use_ca(50, "home")
    now = dt_util.now()
    judged = now.date() - timedelta(days=1) if now.hour < 12 else now.date()
    rows = {}
    class P:
        def mode(self):
            return "on"
        def night_target(self, r):
            return r
        def plug_row(self, day):
            return rows.get(day)
    ca._planner = P()
    rows[judged] = [1] * 48
    assert ca.home_assumed()
    for i in range(14, 20):               # 07:00 to 10:00 unplugged / out (always seen:
        rows[judged][i] = 0               # yesterday before noon, today after)
    assert not ca.home_assumed()
    sp = object.__new__(SolarPlanner)
    sp._ca, sp._home, sp._opts = ca, {}, (lambda: ca._opts)
    assert sp._home_chance(now.date(), 14)(now) is None     # learned pattern again
    assert ca.usage_floor(50) == 30.0                       # reserve stays lowered
    ca._usage = None
    assert not ca.home_assumed()


@case
def test_routine_place_visits_are_recorded_from_the_car_tracker():
    ca, _ = _use_ca(50, "home", **{C.CA_ROUTINE_ZONES: ["zone.work"],
                                   C.CA_CAR_LOCATION_ENTITY: "device_tracker.car"})
    ca.hass.states._m["zone.work"] = FakeState("0", {"friendly_name": "Work"})
    async def no_save():
        return None
    ca._save_balance_state = no_save
    class Ev:
        def __init__(self, st):
            self.data = {"new_state": FakeState(st)}
    ca._on_car_location(Ev("not_home"))
    ca._on_car_location(Ev("Shops"))
    assert ca._routine_visits == {}
    ca._on_car_location(Ev("Work"))
    assert ca._routine_visits == {dt_util.now().date().isoformat(): "Work"}


@case
def test_home_more_day_out_still_counts_after_midnight():
    ca, _ = _use_ca(50, "home")
    rows = {}
    class P:
        def mode(self):
            return "on"
        def night_target(self, r):
            return r
        def plug_row(self, day):
            return rows.get(day)
    ca._planner = P()
    import datetime as _dt
    yesterday = _dt.date(2026, 12, 17)
    rows[yesterday] = [1] * 15 + [0] * 23 + [1] * 10     # out all day yesterday
    real = ca_mod.dt_util.now
    try:
        ca_mod.dt_util.now = lambda: _dt.datetime(2026, 12, 18, 0, 30, tzinfo=_dt.timezone.utc)
        assert not ca.home_assumed()                        # 00:30: still judged on yesterday
        ca_mod.dt_util.now = lambda: _dt.datetime(2026, 12, 18, 13, 0, tzinfo=_dt.timezone.utc)
        assert ca.home_assumed()                            # afternoon: today (no row = home)
    finally:
        ca_mod.dt_util.now = real


@case
def test_home_zone_is_never_a_routine_place():
    ca, _ = _use_ca(50, "home", **{C.CA_ROUTINE_ZONES: ["zone.home"]})
    assert ca._routine_zone_names() == set()


def asyncio_run(coro):
    import asyncio
    return asyncio.run(coro)


def main():
    if not _HA_OK:
        return
    for fn in CASES:
        fn(); print(f"  ok  {fn.__name__}")
    print(f"\n{len(CASES)}/{len(CASES)} passed")


if __name__ == "__main__":
    main()
