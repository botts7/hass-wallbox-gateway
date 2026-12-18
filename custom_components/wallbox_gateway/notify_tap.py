"""Where tapping a phone notification goes.

Every notification the assistant sends opens a useful page when tapped,
instead of the companion app's home screen:

1. the path the user set ("Tap opens" on the plug-in reminder), for reminders;
2. else the Wallbox Gateway app (add-on) panel when one is in the sidebar: its
   dashboard has the live status, the Car use buttons and the charge controls;
3. else the charger's device page in Home Assistant, which every install has.

Home Assistant only opens an app panel at its start page (a sub-path such as
/<slug>/charge-assistant still loads the dashboard), so the panel itself is
the target. Android reads ``clickAction``, iOS reads ``url``; both are set.
Other notify services ignore keys they don't know.

Pure, HA-free; charge_assistant.py looks up the panels and the device.
"""

from __future__ import annotations

import re

_PANEL = re.compile(r"(^|_)wallbox_gateway$")


def app_panel(panel_paths) -> str | None:
    """The first Wallbox Gateway app panel (e.g. "local_wallbox_gateway" or
    "<repo>_wallbox_gateway") among the registered frontend panels."""
    for p in panel_paths or ():
        if isinstance(p, str) and _PANEL.search(p):
            return p
    return None


def target(user_path: str | None, panel_paths, device_id: str | None) -> str | None:
    """The path a tap opens, or None to leave the app's default."""
    p = (user_path or "").strip()
    if p:
        return p
    panel = app_panel(panel_paths)
    if panel:
        return f"/{panel}"
    if device_id:
        return f"/config/devices/device/{device_id}"
    return None


def with_tap(data: dict | None, path: str | None) -> dict:
    """``data`` with the tap target added (an existing one is kept)."""
    out = dict(data or {})
    if path:
        out.setdefault("clickAction", path)
        out.setdefault("url", path)
    return out
