<p align="center">
  <img src="custom_components/wallbox_gateway/brand/logo.png" alt="Wallbox Gateway" width="600">
</p>

# Wallbox BLE Gateway — Home Assistant Integration

Native Home Assistant integration for the
[ESP32 Wallbox BLE Gateway](https://github.com/botts7/esp32-wallbox).
Polls the gateway's local HTTP API and exposes the charger as native
HA entities — **no MQTT broker required**.

## Why this exists

The gateway already publishes MQTT discovery topics, so anyone running
[Mosquitto](https://www.home-assistant.io/integrations/mqtt/) gets HA
entities automatically. That's fine for most setups.

> **Avoid duplicate entities:** pick **one** entity source — MQTT discovery
> **or** this integration, not both. If you install this integration, turn
> **HA MQTT Discovery → Off** on the gateway's Config page (firmware v3.2+);
> the gateway then removes its MQTT entities so you don't get two of
> everything. (The HA **Add-on** is just a dashboard panel — it creates
> **no** entities, so it never duplicates anything.)

This integration is for users who:

- Run HA Container, HA Core, or a venv install (no Add-on store,
  often no broker)
- Want a **config-flow wizard** instead of YAML
- Want **native services** to script schedules and current limits
  from the same scripts that already control other HA devices
- Want **statistics → HA Energy dashboard** with proper device classes
- Want to keep one fewer broker process in the loop

## Status

Well past the original roadmap — the integration is at **v0.38.x** with the full
switch / number / select / button / update entity set, schedule services,
charge-cost and solar/grid sensors, a Charge Assistant (smart charge to target,
commute-aware overnight grid floor with hand-back to the charger's own solar by
day, periodic LFP balancing, skipping the overnight grid charge above a level,
a solar cap, and planning the night around tomorrow's solar), solar-by-day +
schedule coexistence, and resilience hardening (a slow endpoint no longer takes
the device unavailable).
See the [CHANGELOG](CHANGELOG.md) and [releases](https://github.com/botts7/hass-wallbox-gateway/releases)
for what's shipped. Remaining goal: submit to HA core (v1.0.0).

## Planning the night around tomorrow's solar

Optional, off by default (Charge Assistant, Smart charge or Smart + Solar;
**Preview** shows the plan without changing anything). Each evening it works
out how much of tomorrow's spare solar the car can actually take and charges
that much less overnight, never below a morning floor (default 50 %).

- **Solar source** (all optional): any forecast integration that feeds HA's
  Energy dashboard (Forecast.Solar, Solcast, Open-Meteo), corrected against your
  production sensor, or a sensor with an hourly spare-solar outlook.
- **When the car is home:** learned from the charger's car-connected history
  (weekdays and weekends apart; only whole hours count; about two weeks before
  it's trusted, and until then the night charges as before), or a manual
  schedule such as `Mon-Fri 17:00-08:00; Sat,Sun 00:00-24:00`.
- **Limits per hour:** the charger's power (learned from its own readings) and
  the inverter's output (an optional rated size, any size incl. three-phase,
  else the most it has been seen to make).
- The **Tonight's planned charge** sensor explains each plan; an optional
  evening notification says the same.

Charge timing (window finish, departure, cheapest window) uses the learned
charger power and allows for charging losses.

## Installation

### Via the Marketplace (Home Assistant 2026.11 and newer)

1. Settings → Marketplace → **Add from link** (it asks you to connect GitHub
   the first time)
2. Paste this repo URL and install **Wallbox BLE Gateway**
3. Restart Home Assistant (a repair offers to do it for you)
4. Settings → Devices & Services → Add Integration → search "Wallbox"

**Beta versions:** the Marketplace offers stable releases only. To get
pre-releases, go to Settings → Devices & Services → Marketplace, open the
**Wallbox BLE Gateway** device and turn on its **Pre-release** switch (it's
off by default).

### Via HACS (Home Assistant 2026.10 and older)

1. HACS → Integrations → ⋮ → Custom repositories
2. Paste this repo URL, choose category **Integration**
3. Install **Wallbox BLE Gateway**, restart HA
4. Settings → Devices & Services → Add Integration → search "Wallbox"

For a beta, use ⋮ → **Redownload** and turn on **Show beta versions**.

### Manual

Copy `custom_components/wallbox_gateway/` into your HA config directory's
`custom_components/` folder, restart HA, then add the integration from
Settings → Devices & Services.

## Configuration

When adding the integration you'll be asked for:

- **Gateway host** — local IP or mDNS name (e.g. `192.168.1.42` or
  `wallbox-gw.local`)
- **Username** — defaults to `admin`. Leave blank if web auth is off.
- **Password** — the gateway's web-auth password if set; same value
  as the OTA password (shown on the serial log at boot).
- **Poll interval** — seconds between gateway pulls. Default 10.

The integration probes `/api/health` + `/api/status` to confirm
connectivity and pulls the charger serial number as the device's
stable unique-id.

### Heartbeat failsafe

If the gateway's heartbeat failsafe is on (gateway `/config` > Heartbeat
Failsafe, firmware with the failsafe), the integration sends the heartbeat
for you every 20 s while Home Assistant runs. There is nothing to set up in the integration, and no
heartbeat automation is needed. If Home Assistant stops, the heartbeats
stop and the gateway lowers the charger to its failsafe current and leaves
it there. Older firmware is never sent a heartbeat.

To have the current put back after a trip, turn on **Put the current back
after a failsafe trip** (Settings > Devices & services > Wallbox BLE
Gateway > Configure > Failsafe). Home Assistant remembers the charger's
current and sets it again once the heartbeat is back, including after a
restart that took longer than the gateway's timeout. Leave it off if an
automation or load balancer sets the current; it will set it again itself.

## Entities

| Entity | Source | Device class |
|--------|--------|--------------|
| `binary_sensor.<name>_ble_connected`  | `/api/status -> ble` | connectivity |
| `binary_sensor.<name>_charging`       | charger_status == 1 | battery_charging |
| `sensor.<name>_charger_status`        | enum, 20 values (unmapped codes → `unknown`) | enum |
| `sensor.<name>_charging_power`        | kW | power |
| `sensor.<name>_session_energy`        | kWh (measurement, resets) | energy |
| `sensor.<name>_house_power`           | W (if MID meter installed) | power |
| `sensor.<name>_mains_voltage`         | V (L1) | voltage |
| `sensor.<name>_next_scheduled_charge` | next enabled schedule (timestamp) | timestamp |
| `binary_sensor.<name>_plug_reminder`  | a charge is due soon and the car isn't plugged in | — |
| `sensor.<name>_last_burst_energy`     | kWh of the most recent recorded charge burst (fw v3.2+) | energy |
| `sensor.<name>_charge_log_count`      | recorded charge bursts (diagnostic, fw v3.2+) | — |
| `sensor.<name>_ble_rssi`              | dBm (disabled by default — diagnostic) | signal_strength |
| `switch.<name>_charging`              | start / stop charging | switch |
| `switch.<name>_lock`                  | lock / unlock charger | switch |
| `switch.<name>_auto_lock`             | auto-lock-after-disconnect (60 s default window) | switch |
| `number.<name>_max_current`           | 6 – 32 A slider | current |
| `select.<name>_eco_smart_mode`        | Disabled / Full Green / Eco Smart | — |
| `button.<name>_refresh_now`           | force the coordinator to poll immediately | update |
| `sensor.<name>_tonight_s_planned_charge` | kWh planned from the grid tonight; attributes explain the plan (solar planner on) | — |

## Compatibility

- Home Assistant **2024.12** or newer
- Gateway firmware **v3.0.0** or newer (`/api/health` + the diagnostic
  endpoints landed in 3.0). The `last_burst_energy` / `charge_log_count`
  sensors need **v3.2.0+** (the charge-interval capture).

### Integration ↔ Add-on

The integration works standalone (entities + controls). The optional
[Wallbox Gateway Add-on](https://github.com/botts7/wallbox-gateway-ha-addon)
is the rich config GUI (Charge Assistant, multi-gateway) and reaches this
integration over the `get_config`/`set_config` services. Keep them matched:

| Integration | Pairs with Add-on | Notes |
|------------:|:------------------|:------|
| **≥ 0.38.0** | **≥ 0.58.0** | Solar plan, home schedule, inverter size and solar cap fields in the Add-on. |
| **≥ 0.18.0** | **≥ 0.40.0** | Config bridge in stable releases, no pre-release switch needed (Marketplace or HACS). |
| 0.17.0b4 (beta) | 0.23.0 – 0.39.x | Bridge was beta-only; the Add-on's Charge Assistant needed it. |
| ≤ 0.14.x | — | No config bridge; the Add-on's Charge Assistant page can't connect. |

Keeping the **gateway firmware** current matters too: this integration reads
`gw_fw` from `/api/status` (added in firmware v3.2.0-beta.8) and logs a one-time
warning when the firmware is older than **v3.0.0** — below that, older firmware
can leave entities blank. Known-good set: **firmware v3.2.0-beta.8+ · integration
0.18.0+ · add-on 0.41.0+**.

## License

MIT. See [LICENSE](LICENSE).
