"""Live solar / grid split of the car's charging power (firmware discussion #10).

r_lse ``active_feature.surplus_power`` is the solar AVAILABLE to the charger:
what the meter sees going out to the grid plus what the car already draws
(verified on a Pulsar Plus + meter: car 7.0 kW -> surplus ~8.9 kW; car idle ->
surplus capped at the export limit). So the car takes solar up to the surplus
and the grid supplies the rest. Same rule as the gateway's wb_lse_split.h.

Pure, HA-free; the coordinator feeds it the r_lse values.
"""

from __future__ import annotations


def split_kw(charging_kw: float | None, surplus_kw: float | None) -> tuple[float | None, float | None]:
    """Return (solar_kw, grid_kw) going into the car.

    Both are None when either input is unknown (no live session yet, or a
    charger without a meter that never reports surplus), so the sensors read
    unknown rather than a guessed 0.
    """
    if charging_kw is None or surplus_kw is None:
        return None, None
    charging = max(0.0, float(charging_kw))
    surplus = max(0.0, float(surplus_kw))
    if surplus >= charging:
        return charging, 0.0
    return surplus, charging - surplus
