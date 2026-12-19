"""Put the charging current back after a gateway failsafe trip (opt-in).

When the gateway's heartbeat failsafe trips it lowers the charger to the
failsafe current and leaves it there: the next heartbeat ends the trip but
restores nothing, because the firmware doesn't know what the controller
wants. With this option on, the integration remembers the charger's max
current while the failsafe is not tripped (saved to disk, so it survives a
Home Assistant restart) and sets it again after a trip, right after the
first heartbeat that ends it.

A trip is noticed two ways:
  - the gateway's /api/status says `failsafe.active` (this covers an HA
    restart that took longer than the timeout: the first poll after the
    restart runs before the first heartbeat), or
  - our own successful heartbeats were further apart than the gateway's
    timeout (HA kept running but couldn't reach the gateway, or the
    integration was disabled for a while).

Off by default: if an automation or load balancer sets the current, that
should put it back, not this.
"""

from __future__ import annotations

import logging
from typing import Any

from .const import CONF_FAILSAFE_RESTORE, DOMAIN

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
RESTORE_WAIT_MS = 5000
RESTORE_TIMEOUT_S = 8.0
MAX_TRIES = 3


def charger_max_current(data: Any) -> int | None:
    """The charger's max current from coordinator data (r_dat.cur, the value
    the failsafe itself lowers; falls back to cm)."""
    if not isinstance(data, dict):
        return None
    st = data.get("charger_status")
    if not isinstance(st, dict):
        return None
    for key in ("cur", "cm"):
        v = st.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return int(round(v))
    return None


def failsafe_state(data: Any) -> dict:
    raw = data.get("raw_status") if isinstance(data, dict) else None
    fs = raw.get("failsafe") if isinstance(raw, dict) else None
    return fs if isinstance(fs, dict) else {}


def restore_amps(saved: int | None, failsafe_amps: Any) -> int | None:
    """The current to set after a trip, or None when there is nothing to
    put back (nothing saved, or it was already at or below the failsafe
    current, so the trip didn't lower it)."""
    if not isinstance(saved, int) or saved <= 0:
        return None
    try:
        fs = int(failsafe_amps)
    except (TypeError, ValueError):
        fs = 0
    return saved if saved > fs else None


class FailsafeRestore:
    """Tracks the pre-trip current and restores it. Driven by
    FailsafeHeartbeat: observe() every tick, after_heartbeat() after each
    successful heartbeat."""

    def __init__(self, hass: Any, entry: Any, coordinator: Any, store: Any = None) -> None:
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._store = store
        self._saved: int | None = None
        self._pending = False     # a trip was seen and not yet handled
        self._tries = 0
        self._skip_data: Any = None   # poll data that predates the last handled trip
        self._last_ok: float | None = None

    async def async_load(self) -> None:
        if self._store is None and self._hass is not None:
            from homeassistant.helpers.storage import Store

            self._store = Store(
                self._hass, STORE_VERSION, f"{DOMAIN}.failsafe_{self._entry.entry_id}"
            )
        if self._store is None:
            return
        stored = await self._store.async_load() or {}
        amps = stored.get("amps")
        if isinstance(amps, int) and amps > 0:
            self._saved = amps

    @property
    def enabled(self) -> bool:
        return bool((getattr(self._entry, "options", None) or {}).get(CONF_FAILSAFE_RESTORE))

    @property
    def saved_amps(self) -> int | None:
        return self._saved

    @property
    def pending(self) -> bool:
        return self._pending

    def observe(self, data: Any) -> None:
        """Every tick: note a reported trip, or remember the current while
        there is none."""
        if data is self._skip_data:
            return
        fs = failsafe_state(data)
        if fs.get("active") is True:
            self._pending = True
            return
        if self._pending or fs.get("active") is not False:
            return
        amps = charger_max_current(data)
        if amps is not None and amps != self._saved:
            self._saved = amps
            if self._store is not None:
                self._store.async_delay_save(lambda: {"amps": self._saved}, 5)

    async def after_heartbeat(self, now: float, data: Any) -> None:
        """After a successful heartbeat: spot a heartbeat gap longer than the
        timeout, and restore the current if a trip was seen."""
        fs = failsafe_state(data)
        timeout = fs.get("timeout_s")
        if (
            self._last_ok is not None
            and isinstance(timeout, (int, float))
            and timeout > 0
            and now - self._last_ok > timeout
        ):
            self._pending = True
        self._last_ok = now
        if not self._pending:
            return
        # The poll data we hold may still say "active" until the next poll;
        # don't count that as a new trip.
        self._skip_data = data
        amps = restore_amps(self._saved, fs.get("amps"))
        if not self.enabled or amps is None:
            if not self.enabled:
                _LOGGER.info(
                    "Wallbox gateway failsafe tripped and has cleared; the "
                    "charger stays at the failsafe current (restore is off)"
                )
            self._pending = False
            self._tries = 0
            return
        try:
            await self._coordinator.client.get(
                f"/api/command?action=current&value={amps}&wait={RESTORE_WAIT_MS}",
                timeout=RESTORE_TIMEOUT_S,
            )
        except Exception as err:  # noqa: BLE001 - retried after the next heartbeat
            self._tries += 1
            if self._tries >= MAX_TRIES:
                _LOGGER.warning(
                    "Wallbox gateway: could not restore %d A after the failsafe "
                    "trip (%s: %s); giving up, set the current by hand",
                    amps, type(err).__name__, err,
                )
                self._pending = False
                self._tries = 0
            return
        _LOGGER.info(
            "Wallbox gateway failsafe cleared: restored the charger to %d A", amps
        )
        self._pending = False
        self._tries = 0
        refresh = getattr(self._coordinator, "async_request_refresh", None)
        if refresh is not None:
            await refresh()
