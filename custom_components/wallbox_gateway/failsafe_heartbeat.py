"""Heartbeat for the gateway's failsafe (esp32-wallbox #98, #101).

With the failsafe turned on in the gateway's /config, the gateway lowers the
charger to a safe current when no heartbeat arrives for its timeout (default
180 s, 60 to 3600 s). This module sends that heartbeat (POST /api/heartbeat)
while Home Assistant is running, so a user doesn't have to write an
automation for it.

It is driven by the gateway's own /api/status: firmware with the failsafe
reports a `failsafe` object there, firmware without it doesn't and is never
sent anything. Turning the failsafe on in the gateway is the switch; the
only integration option is whether to put the current back after a trip
(failsafe_restore.py, off by default).

The heartbeat goes out every 20 s whether the failsafe is on or off. A
heartbeat is cheap on the gateway (no BLE, just a timestamp), and beating
while it is off means a gateway that reboots with the failsafe newly on, or
with a shorter timeout, is already covered: the integration only sees the
new setting at its next poll, which can be minutes away, while the gateway
counts its timeout (60 s minimum) from boot. 20 s keeps three heartbeats
inside that minimum.

The heartbeat has its own timer rather than riding the coordinator poll, so a
long poll interval can't starve it.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval

from .const import HTTP_TIMEOUT
from .failsafe_restore import FailsafeRestore

_LOGGER = logging.getLogger(__name__)

ENDPOINT_HEARTBEAT = "/api/heartbeat"

TICK_S = 5           # how often we check whether a heartbeat is due
INTERVAL_S = 20.0    # three per the firmware's 60 s minimum timeout


def heartbeat_interval(raw_status: Any) -> float | None:
    """Seconds between heartbeats, or None for firmware without the failsafe."""
    if not isinstance(raw_status, dict):
        return None
    if not isinstance(raw_status.get("failsafe"), dict):
        return None
    return INTERVAL_S


def failsafe_enabled(raw_status: Any) -> bool:
    fs = (raw_status or {}).get("failsafe") if isinstance(raw_status, dict) else None
    return isinstance(fs, dict) and fs.get("enabled") is True


def heartbeat_due(now: float, last_sent: float | None, interval: float | None) -> bool:
    """True when a heartbeat should go out now."""
    if interval is None:
        return False
    return last_sent is None or now - last_sent >= interval


class FailsafeHeartbeat:
    """Sends the failsafe heartbeat for one gateway (one config entry)."""

    def __init__(
        self, hass: HomeAssistant, entry: Any, coordinator: Any,
        restore: FailsafeRestore | None = None,
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._restore = restore or FailsafeRestore(hass, entry, coordinator)
        self._last_sent: float | None = None
        self._inflight = False
        self._supported = False  # firmware has the failsafe, last we saw
        self._enabled: bool | None = None  # failsafe on, per the last reply
        self._failing = False    # last send failed (log once per outage)

    async def async_start(self) -> Callable[[], None]:
        """Load the saved pre-trip current, then start(). Returns the
        unsubscribe callable for entry.async_on_unload."""
        await self._restore.async_load()
        return self.start()

    def start(self) -> Callable[[], None]:
        """Start the timer and send one heartbeat now if the firmware has the
        failsafe. Returns the unsubscribe callable for entry.async_on_unload."""
        unsub = async_track_time_interval(
            self._hass, self._on_tick, timedelta(seconds=TICK_S)
        )
        self._spawn()
        return unsub

    @callback
    def _on_tick(self, _now: Any) -> None:
        self._spawn()

    def _spawn(self) -> None:
        # Tied to the entry, so an unload or reload cancels a send in flight.
        self._entry.async_create_background_task(
            self._hass, self.async_tick(), name="wallbox_gateway failsafe heartbeat"
        )

    async def async_tick(self) -> None:
        data = self._coordinator.data or {}
        raw = data.get("raw_status")
        interval = heartbeat_interval(raw)
        if interval is None:
            self._supported = False
            self._enabled = None
            self._last_sent = None
            return
        if not self._supported:
            self._supported = True
            _LOGGER.debug(
                "Wallbox gateway has the heartbeat failsafe: heartbeat every %.0f s",
                interval,
            )
        self._restore.observe(data)
        now = time.monotonic()
        if self._inflight or not heartbeat_due(now, self._last_sent, interval):
            return
        self._inflight = True
        try:
            reply = await self._coordinator.client.post(
                ENDPOINT_HEARTBEAT, timeout=HTTP_TIMEOUT
            )
        except Exception as err:  # noqa: BLE001 - retried on the next tick
            if not self._failing:
                self._failing = True
                _LOGGER.warning(
                    "Wallbox gateway failsafe heartbeat failed (%s: %s); retrying "
                    "every %d s. If the failsafe is on, the gateway lowers the "
                    "charger to its failsafe current when this lasts past its "
                    "timeout.",
                    type(err).__name__, err, TICK_S,
                )
            return
        finally:
            self._inflight = False
        self._last_sent = now
        if self._failing:
            self._failing = False
            _LOGGER.info("Wallbox gateway failsafe heartbeat is getting through again")
        await self._restore.after_heartbeat(now, data)
        enabled = failsafe_enabled({"failsafe": reply})
        if enabled != self._enabled:
            self._enabled = enabled
            _LOGGER.info(
                "Wallbox gateway failsafe is %s; heartbeat every %.0f s%s",
                "on" if enabled else "off", interval,
                "" if enabled else " so it is covered once turned on",
            )
