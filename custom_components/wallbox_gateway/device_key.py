"""The stable key a gateway's device and entities are registered under.

Entity unique ids and the device identifier are ``<key>_<entity>``, keyed by
the charger serial. The serial comes from /api/status (``chg_sn``), which is
empty for a few seconds after a gateway boot, before BLE has read it. If Home
Assistant started then, every entity was created under the config entry id
instead: a second device with a duplicate ``_2`` entity set, and the original
entities went unavailable until the next restart (29 Nov 2026).

The config flow already stores the serial as the entry's unique id when it
sets up the gateway (falling back to the host when the serial wasn't readable
then), so that is the fallback before the entry id.

Pure, HA-free.
"""

from __future__ import annotations


def device_key(chg_sn: str | None, entry_unique_id: str | None,
               host: str | None, entry_id: str) -> str:
    """Charger serial from the live status, else the serial saved on the
    config entry, else (never seen a serial) the config entry id."""
    if chg_sn:
        return chg_sn
    if entry_unique_id and entry_unique_id != host:
        return entry_unique_id
    return entry_id
