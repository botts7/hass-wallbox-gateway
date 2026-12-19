"""Failsafe heartbeat (fw #101): when to send, how often, and that it never
talks to firmware without the failsafe. Uses a fake coordinator/client, no
running Home Assistant. Run:  py tests/test_failsafe_heartbeat.py
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "custom_components"))

try:
    import wallbox_gateway.failsafe_heartbeat as hb
    _HA_OK = True
except Exception as e:  # pragma: no cover - environment without HA
    print(f"--- test_failsafe_heartbeat: SKIPPED (HA not importable: {e})")
    _HA_OK = False

CASES = []
def case(fn):
    CASES.append(fn); return fn


def _st(enabled=True, timeout_s=180, **extra):
    fs = {"enabled": enabled, "active": False, "reason": "none", "amps": 8,
          "timeout_s": timeout_s, "trip_on_ha_offline": False, "hb_age_s": None}
    fs.update(extra)
    return {"failsafe": fs}


class FakeClient:
    def __init__(self, fail=False, enabled=True):
        self.posts = []
        self.fail = fail
        self.enabled = enabled
    async def post(self, path, timeout=6.0):
        self.posts.append(path)
        if self.fail:
            raise TimeoutError("timeout on " + path)
        return {"enabled": self.enabled, "active": False, "timeout_s": 60}


class FakeEntry:
    def __init__(self):
        self.tasks = []
    def async_create_background_task(self, hass, coro, name):
        self.tasks.append(name)
        coro.close()


class FakeCoord:
    def __init__(self, raw_status, client=None):
        self.data = {"raw_status": raw_status}
        self.client = client or FakeClient()


def _run(coro):
    return asyncio.run(coro)


def _beat(coord, clock):
    h = hb.FailsafeHeartbeat(hass=None, entry=FakeEntry(), coordinator=coord)
    orig = hb.time.monotonic
    def tick(t):
        clock[0] = t
        _run(h.async_tick())
    hb.time.monotonic = lambda: clock[0]
    return h, tick, orig


# ── heartbeat_interval ──────────────────────────────────────────────
@case
def test_no_failsafe_object_means_no_heartbeat():
    # Firmware before #101: /api/status has no failsafe object.
    assert hb.heartbeat_interval({"fw": "3.2.25"}) is None
    assert hb.heartbeat_interval({}) is None
    assert hb.heartbeat_interval(None) is None
    assert hb.heartbeat_interval({"failsafe": None}) is None


@case
def test_failsafe_firmware_beats_every_20s_on_or_off():
    # On or off, any timeout: a gateway that reboots with the failsafe newly on
    # (or a shorter timeout) is covered before the next coordinator poll.
    for st in (_st(), _st(enabled=False), _st(timeout_s=60), _st(timeout_s=3600),
               _st(timeout_s=None)):
        assert hb.heartbeat_interval(st) == 20, st
    assert 60 / hb.heartbeat_interval(_st()) >= 3   # 3 per the minimum timeout


@case
def test_failsafe_enabled_only_on_real_true():
    assert hb.failsafe_enabled(_st()) is True
    assert hb.failsafe_enabled(_st(enabled=False)) is False
    assert hb.failsafe_enabled(_st(enabled="true")) is False
    assert hb.failsafe_enabled({}) is False
    assert hb.failsafe_enabled(None) is False


@case
def test_heartbeat_due():
    assert hb.heartbeat_due(100, None, 60) is True
    assert hb.heartbeat_due(100, 50, 60) is False
    assert hb.heartbeat_due(110, 50, 60) is True
    assert hb.heartbeat_due(100, None, None) is False


# ── FailsafeHeartbeat.async_tick ────────────────────────────────────
@case
def test_sends_every_20s():
    coord = FakeCoord(_st())
    clock = [1000.0]
    h, tick, orig = _beat(coord, clock)
    try:
        tick(1000); assert coord.client.posts == ["/api/heartbeat"]
        tick(1005); tick(1015); assert len(coord.client.posts) == 1
        tick(1020); assert len(coord.client.posts) == 2
        tick(1040); assert len(coord.client.posts) == 3
    finally:
        hb.time.monotonic = orig


@case
def test_beats_while_failsafe_off():
    coord = FakeCoord(_st(enabled=False), FakeClient(enabled=False))
    clock = [0.0]
    h, tick, orig = _beat(coord, clock)
    try:
        tick(0); tick(20)
        assert len(coord.client.posts) == 2
    finally:
        hb.time.monotonic = orig


@case
def test_never_posts_to_old_firmware():
    coord = FakeCoord({"fw": "3.2.25"})
    clock = [0.0]
    h, tick, orig = _beat(coord, clock)
    try:
        for t in range(0, 600, 5):
            tick(t)
        assert coord.client.posts == []
    finally:
        hb.time.monotonic = orig


@case
def test_failed_send_retries_next_tick():
    client = FakeClient(fail=True)
    coord = FakeCoord(_st(), client)
    clock = [0.0]
    h, tick, orig = _beat(coord, clock)
    try:
        tick(0); tick(5)
        assert len(client.posts) == 2     # not held back by the interval
        client.fail = False
        tick(10); assert len(client.posts) == 3
        tick(15); assert len(client.posts) == 3   # now on the interval again
        tick(30); assert len(client.posts) == 4
    finally:
        hb.time.monotonic = orig


@case
def test_firmware_downgrade_stops_and_upgrade_sends_at_once():
    coord = FakeCoord(_st())
    clock = [0.0]
    h, tick, orig = _beat(coord, clock)
    try:
        tick(0); assert len(coord.client.posts) == 1
        coord.data["raw_status"] = {"fw": "3.2.25"}
        tick(100); assert len(coord.client.posts) == 1
        coord.data["raw_status"] = _st()
        tick(105); assert len(coord.client.posts) == 2
    finally:
        hb.time.monotonic = orig


@case
def test_start_registers_timer_and_kicks_once():
    seen = {}
    def fake_track(hass, cb, delta):
        seen["cb"], seen["delta"] = cb, delta
        return lambda: seen.setdefault("unsubbed", True)
    orig = hb.async_track_time_interval
    hb.async_track_time_interval = fake_track
    try:
        entry = FakeEntry()
        h = hb.FailsafeHeartbeat(hass=object(), entry=entry, coordinator=FakeCoord(_st()))
        unsub = h.start()
        assert seen["delta"].total_seconds() == hb.TICK_S
        assert len(entry.tasks) == 1          # immediate first beat
        seen["cb"](None)
        assert len(entry.tasks) == 2          # each tick runs on the entry
        unsub(); assert seen.get("unsubbed") is True
    finally:
        hb.async_track_time_interval = orig


@case
def test_no_coordinator_data_is_safe():
    coord = FakeCoord(None)
    coord.data = None
    clock = [0.0]
    h, tick, orig = _beat(coord, clock)
    try:
        tick(0)
        assert coord.client.posts == []
    finally:
        hb.time.monotonic = orig


def main():
    if not _HA_OK:
        CASES.clear()
        return
    for fn in CASES:
        fn(); print(f"  ok  {fn.__name__}")
    print(f"\n{len(CASES)}/{len(CASES)} passed")


if __name__ == "__main__":
    main()
