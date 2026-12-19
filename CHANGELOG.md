# Changelog

All notable changes to the Wallbox BLE Gateway HA integration.

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.40.1] - 2026-12-19

### Fixed
- **A tap on a non-admin user's phone opens a page they can use.** App panels
  are admin-only, so a notification sent to, say, a partner's phone now opens
  the charger's device page instead of the Wallbox Gateway app. Each phone
  gets its own target.
- **Car use with more than one gateway:** if one gateway fails to change, the
  others still do, and the error is reported afterwards.
- **One notification when you change Car use as an "until" ends,** not a
  "back to Normal" followed by the new mode.
- **The planned start message quotes the real stop time** (for example "by
  05:57" with the 3 minute edge margin), not the window end.

## [0.40.0] - 2026-12-19

### Added
- **Car use: Normal, Home more or Away** (new select, and the
  `wallbox_gateway.set_car_use` action), for when your routine changes.
  - *Home more* (leave, working from home): the commute reserve and morning
    floor drop to a home reserve (default 30%), the solar plan counts the car
    as home by day, and top-ups wait for the cheap window.
  - *Away*: no grid charging to a target (it never stops a charge it didn't
    start), no periodic balance, and plug-in and balance reminders are muted.
    The critical level still applies.
  - An optional "until" date puts it back to Normal at 3 pm that day.
- **Car use suggestions** (on by default when the solar plan is on Preview or
  On; turn them off on the app's Charge Assistant page). The assistant learns when the car is
  usually out (from the car's location, or plug-in times if there's no
  location) and, checking at about 10 am and 7 pm, suggests *Home more* when
  the car has been home for longer than your usual break, or *Normal* when
  your routine is back. It works with any days, shifts or rosters, not just a
  Monday to Friday job. Each notification has *Switch* and *Not now* buttons
  (expand the notification to see them); nothing changes until you tap one.
  Optional: pick a routine zone such as Work, so the car's tracker going
  there while on *Home more* asks about going back to Normal.
- **Tapping any assistant notification opens a page:** your *Tap opens* path
  if you set one, otherwise the Wallbox Gateway app (called add-on before
  HA 2026.2), otherwise the charger's device page.
- **One-off battery balance:** *Balance tonight*, *Balance now* and *Cancel
  balance* buttons, and the `wallbox_gateway.balance_charge` action.
- **Live solar / grid split** of the charging power.
- **Feeds the gateway's heartbeat failsafe.** With the failsafe turned on in
  the gateway (`/config` > Heartbeat Failsafe, gateway firmware with
  esp32-wallbox #101), the integration sends `POST /api/heartbeat` every
  20 s while Home Assistant runs, so no heartbeat automation is needed. It
  also beats while the failsafe is off, so turning it on (which reboots the
  gateway) is covered before the next poll. Firmware without the failsafe is
  never sent anything. A failed heartbeat is retried every 5 s and logged
  once.
- **Put the current back after a failsafe trip** (Configure > Failsafe, off
  by default). The gateway leaves the charger at the failsafe current after
  a trip; with this on, Home Assistant remembers the charger's current
  (kept across restarts) and sets it again after the first heartbeat that
  ends the trip. Leave it off if an automation or load balancer sets the
  current.
- **Choose when to charge within the cheap window:** *As late as possible*
  (the default, as before), *Centred*, or *As early as possible*, so a car
  that charges slower than planned still finishes inside the window.
- **Stay a few minutes inside both window edges** (default 3 minutes). A charge
  that ran to the window end was stopped about 50 seconds after it, and a
  provider that logs in 5 or 15 minute blocks can bill that block at the next
  rate. Note: with the default, charges now start and stop 3 minutes inside
  the window.
- **A notification when the car charges slower than the charger offers.**
  When the car draws well below what the charger offers with the full current
  available, you get one notification (with the rate and a hint to check for
  a power limit in the Wallbox app or a limit in the car), and another when
  it's back to full speed. It's sent once, not again after a restart. Turn it
  off with `rate_limit_notify: false`. A car capped at 12 A for a week in
  late November is what prompted it.

### Fixed
- **No more "health / boot / diag could not be read" warnings.** The gateway's
  diagnostics pages were fetched with the status every 10 seconds on a 4 second
  budget, and the gateway (which answers one request at a time) let them time
  out now and then. They're now read once a minute with an 8 second budget,
  which also halves the requests the gateway has to answer.
- **"Check for updates" finds a new gateway firmware straight away.** The
  firmware update only looked at GitHub every 3 hours, so a new release could
  take that long to show. A manual check (Settings > Updates > Check for
  updates) now looks at GitHub too, at most once a minute.

## [0.39.0] - 2026-12-01

### Added
- **Choose how the battery balance runs.** The balance used to charge to the
  balance level from wherever the car was, every N days. New options:
  - **Balance type:** *Top up from any level* (the default, as before) or
    *From low*, a real balance as BYD describes it (about 30% to 100%). Once
    due, it waits for a night the car is plugged in at or below the start
    level, then keeps the balance level until it's reached, for up to 3 days.
    Only a balance that started low counts as done.
  - **Start level** for *From low* (default 30%).
  - **How to finish:** *Cheap hours and solar* (the window, then the charger's
    own solar, over more than one night if needed) or *Finish overnight* (may
    start before the cheap window to reach the level by the window end).
  - **Reminder:** with *From low*, a notification when no balance has happened
    for twice the interval, then once per interval. It never forces a top-up.

### Changed
- **Install instructions cover the Home Assistant Marketplace** (HA 2026.11
  and newer), including how to get beta versions with the repository's
  Pre-release switch. The HACS steps stay for HA 2026.10 and older.
- The manifest now lists its category (`energy.ev_charging`) for the
  Marketplace catalog. Older Home Assistant versions ignore it.

### Fixed
- **Charge times follow what the car really draws.** The learned charge power
  is the charger's top rate over two weeks, so when a car or a fault limits
  the draw (a car taking 12 A / 2.9 kW from a Wallbox offering 32 A), timed
  charges kept planning at the old 7 kW and started far too late. Readings
  now record whether the full current was on offer (our own grid charge, or
  the sun down). When the latest such charge sits well below the learned
  power, charge times use the rate the car actually takes, and a warning in
  the log says so. The first full-speed charge after the limit lifts switches
  back. The slow end of a charge to 100% doesn't count as a limit.
- **No more duplicate "_2" entities after a gateway reboot.** Straight
  after the gateway boots it doesn't report the charger serial for a few
  seconds. If Home Assistant started or reloaded the integration then, every
  entity was created under a second device with `_2` entity ids, and the
  originals went unavailable until the next restart. The integration now
  falls back to the serial it saved when the gateway was set up, and the
  Charge Assistant picks its live entities over any stale duplicate. If you
  have an old duplicate device, delete it from the integration's page.
- **Car connected counts OCPP "Finishing" as plugged in** (session over,
  cable still in) when it falls back to the status code, matching the
  gateway firmware. Straight after a gateway reboot, firmware #93 reports
  the plug state as unknown until its first status poll; the sensor then
  reads unknown, not unplugged.

## [0.38.1] - 2026-11-25

### Changed
- **The floor at any time waits for today's sun when it will get there.**
  Plugged in below the floor by day, the car is left to the charger's own
  solar when the rest of today's forecast will lift it above the floor (with
  25 % to spare). Otherwise it charges to the floor from the grid straight
  away; if the forecast drops while it waits, the grid top-up starts then.

- **Critical level (optional, off by default).** Below it the car is charged
  to it from the grid straight away, whatever the forecast or the cheap
  window; above it the floor rules take over. Works with the solar planner off
  too.

- **Wait for cheap hours (optional, off by default).** A critical or floor
  top-up outside the cheap window waits for the window, unless the car is
  likely to be needed first: a departure before the window (the daily
  departure time, or an optional departure sensor), or the car being usually
  out in a half hour before it. When it's usually out is learned from an
  optional car location entity (any device_tracker, person, or a
  binary_sensor that's on at home), else from the charger's plug-in history.
  Not enough history yet means it charges now.
- **A calendar as the departure source.** The departure entity can be a
  calendar: its next timed event (all-day events don't count) is the next
  departure, optionally only events containing a keyword (title, description
  or location, any case). Events located at "home" don't count. Read with
  calendar.get_events every 10 minutes; the calendar's own attributes are the
  fallback. Times without a zone are read in HA's time zone.
- **Departure helpers of every kind.** A date-and-time helper is that moment;
  a time-only helper (e.g. 18:00) means the next time it comes round; a
  date-only helper has no time, so it's ignored (before, it read as midnight).

### Fixed
- **The "Charging will start in 5 min" notification arrives straight away
  and goes away if the charge is called off.** It's now sent as
  time-sensitive (it reached a phone about 7 minutes late) for a daytime
  countdown outside the cheap window, and tagged: a cancelled countdown is
  removed from the phone, and a started one is replaced by "Charging now".
  The nightly countdown inside the window stays normal priority, so it never
  wakes anyone.
- **"Wait for cheap hours" only looks at the half hours before the window.**
  A check at 21:26:39 ran on to 00:00:39 and judged the half hour starting at
  the window itself, so it charged instead of waiting. It now logs why it
  charges now (which departure or half hour), and any failure as a warning.
- **An HA restart no longer marks the car as out.** A restart resets the car
  tracker's and the charger's "last changed", so the half hour of a restart
  was learned as "out" (or unplugged). That half hour is now skipped, and the
  car-location pattern is rebuilt from the recorder on every start.
- **"Wait for cheap hours" works straight after a restart or settings
  change.** The first check ran before the solar planner (which holds the
  car's usual pattern) had started, so it saw no pattern, treated the car as
  needed and started a top-up that should have waited. The planner and a
  departure calendar now load before the first check.
- **A floor or critical charge keeps its stop level across an HA restart,**
  instead of being stopped by the window and restarted by the floor rule.
- **A floor charge's 5-minute countdown is no longer cancelled by the cheap
  window,** and "Start now" during it takes the assistant's own start, so it
  stops at the floor and hands back to solar. Before, the countdown was
  cancelled on the next check, "Start now" fell back to the plain charging
  switch, and the charge ran past the floor on grid power.

## [0.38.0] - 2026-11-19

### Added
- **Plan the night around tomorrow's solar** (Smart charge and Smart + Solar,
  off by default; Preview shows the plan without changing anything). Works out
  how much of tomorrow's spare solar the car can actually take, and charges
  that much less overnight, never below a morning floor (default 50 %).
  - Solar source: any installed forecast integration (Forecast.Solar, Solcast,
    Open-Meteo) corrected against a production sensor, or a sensor with an
    hourly spare-solar outlook (e.g. Solar Comfort's).
  - Only hours when the car is likely home and plugged in for the whole hour
    count. When it's home is learned from the charger (weekdays and weekends
    apart, about two weeks before it's trusted; until then nothing counts and
    the night charges as before), or set by hand with an optional home
    schedule such as `Mon-Fri 17:00-08:00; Sat,Sun 00:00-24:00`.
  - Each hour is capped at what the charger can take and at the inverter's
    output: an optional inverter size (any size, three-phase as the total),
    else the most it has been seen to make.
  - Sensor "Tonight's planned charge" explains the plan; optional evening note.
- **The floor holds at any time, not only overnight.** With the planner On, a
  car plugged in below the floor outside the cheap window is charged to the
  floor straight away, unless the window starts within 2 hours. At the floor
  it stops and hands back to the charger's own solar.
- **Solar cap for Smart charge with hand back to solar.** With hand back on,
  the charger's own Eco-Smart solar kept filling the car to 100 %. A new
  setting ("stop solar charging at this battery level", for example 90 %)
  pauses that solar charge at the cap and holds the pause, so auto-resume
  doesn't start it again. The hold ends, and the charger's own solar is
  handed back, when the car is unplugged, drops 3 % below the cap, or the cap
  is turned off. A charge the assistant started itself (a night top-up, a
  trip, a battery balance) is never stopped for the cap. Off by default.
- **The charger's real power is learned** from its own readings (full-speed
  charging, at the wall), so "charge power" is only a starting value.

### Fixed
- **Charge timing counts charging losses.** Window finish, departure, cheapest
  window and multi-car sums used the charge power as if it all reached the
  battery; at about 7 kW at the wall the battery gets about 6.2 kW, so
  just-in-time starts ran about 10 % late. They now use the wall power times
  the charging efficiency.
- **The learned charge power reads the right field on a Pulsar MAX.** It
  sampled r_dat, which has no power reading on a MAX, so nothing was learned;
  it now uses r_sta's, the one the Charging power sensor shows.
- **The check that a Stop at the target actually took works on a Pulsar MAX.**
  It read the same empty field and never saw an ignored Stop. A retry on a
  charger that did stop is safe: the gateway skips a redundant stop.
- The plan says "under 1 kWh" instead of "about 0 kWh" from solar.

## [0.37.7] - 2026-11-16

### Added
- **Skip the overnight grid charge when the car already has enough.** New
  Smart charge option: on the nights you pick (for example Friday and Saturday,
  leaving the weekend to solar), a car at or above the chosen battery level
  isn't charged from the grid. The charger's own Eco-Smart solar fills it by
  day. Below that level the night charges as usual. It lives in HA because the
  charger never knows the car's battery level.
  - Off by default. No nights picked means every night.
  - A night runs noon to noon, so a window starting after midnight belongs to
    the evening before it.
  - An unknown battery level charges as usual, a trip target still wins, a due
    battery-balance night still charges, and a charge the assistant already
    started is never cut short by crossing the level.
  - The Effective charge target sensor shows source `night-skip` when it applies.
  - In both Smart charge and Smart + Solar.

## [0.37.6] - 2026-11-11

### Fixed
- **40 A and 48 A chargers: the Charge Assistant no longer saves a 32 A limit
  nobody chose.** Its settings form pre-filled **Maximum current** with 32 A
  when the charger's real ceiling wasn't known (older versions always did), so
  saving the form capped solar and dynamic charging there. The box is now
  empty unless you typed a value, and empty means the charger's full ceiling.
  A value you saved is kept as it is.
- **New repair: "Solar charging is limited to X A, your charger can do Y A".**
  Shown when Solar or Smart + Solar is on and the saved maximum is below the
  charger's ceiling, so anyone who got the old 32 A pre-fill can clear it. If
  the limit is deliberate, ignore it.
- **The charger's ceiling is known straight after a gateway restart.** Newer
  gateway firmware reports its saved ceiling (`max_current_ceiling`), which is
  used until the first charger poll, so the current slider, schedules and the
  settings form don't fall back to 32 A in the meantime.

## [0.37.5] - 2026-10-31

### Changed
- **Smart charge aims to finish before the cheap window ends, not exactly at
  it.** New option "Finish this many minutes before the window ends" (default
  30 min). The plan used to target the window end with only 10 minutes of
  slack, so a late start or a real charge rate below the configured one (for
  example charging losses: one night gained 7.6 %/h against a modelled
  8.3 %/h) spilled the end of the charge past the window. The start decision
  and the "next charge start" estimate both use it. A departure deadline keeps
  its 10-minute margin.

### Fixed
- **An overnight charge no longer restarts after the window-end stop and runs
  past the target (27 Oct).** Three things lined up: the hand-back `resume` was
  sent without the integration's owner tag, so the gateway logged it as a
  manual command and the assistant then treated its own command as a manual
  override and stood down for 30 minutes; the gateway's resume could send a
  second stop that resumed the paused session (fixed in gateway firmware); and
  hand-back mode left the restarted charge alone as if it were native solar.
  Now the resume is owner-tagged, and a charge that starts within 3 minutes of
  the assistant's own stop is treated as the assistant's, so the target and
  window rules stop it again (once per 30 minutes, never for a charge someone
  else started).
- **The overnight start holds, and no longer waits 40 minutes to retry.** The
  start retry un-paused the charger and restarted it as two racing tasks; on a
  Pulsar MAX the un-pause landing second re-queued the charge under Eco-Smart.
  It's now un-pause, then start, in order. The 40-minute gap was the 30-minute
  manual-override back-off triggered by the untagged resume.
- **Overnight start no longer fights the car (28 Oct: no charge, then charger
  Error).** The start check re-asserted after 12 s. A car takes 10 to 16 s to
  start drawing, and on a Pulsar MAX a start sent while the charger is "waiting
  for car" pauses the session (measured), so the re-assert broke the
  handshake; it then retried every 10 minutes until the charger went into
  Error, and left it paused so Eco-Smart couldn't run in the morning. Now:
  - while the charger is starting or waiting for the car, nothing is sent; it
    checks at 12, 30, 60 and 90 s and succeeds once charging;
  - one re-assert, only if the charger actually took the start back (paused or
    queued by Eco-Smart);
  - if it still hasn't started at 90 s it gives up cleanly: ends the session
    (only if one is started, so a stop can never switch charging on), hands
    control back so Eco-Smart can run, sends one notification ("unplug and
    replug the car"), and doesn't auto-start again until the car is unplugged;
  - a charger Error stops all auto-starts and is notified once;
  - it only trusts a charger status that arrived after its own start (HA polls
    every ~10 s, so at the first check it can still hold the pre-start status;
    a live test caught that being read as "taken back");
  - it reads the charger's fast status (refreshed every 10 s) rather than the
    slow one (every 30 s), and doesn't re-assert at the first check unless the
    charger has visibly reacted to the start (29 Oct: the slow status still
    said "queued" 12 s after a start that was already waiting for the car).
  Safe for chargers we can't test: the original Pulsar gets no stop or
  hand-back at give-up, and its re-assert is a plain start.
- **A charge the assistant started survives a Home Assistant restart.** It
  saves a small record when it starts a charge and, after a restart, takes the
  charge back only when everything still matches (car plugged in and charging,
  gateway still crediting the integration, charger still in manual mode, same
  session). Before, a restart mid-charge left the window-end stop undone and
  the car charged on at peak rates. Tested live with a restart during a charge.
- **The window-end stop and the planned start happen within a minute.** The
  assistant now checks every minute instead of every 5 (the stop came almost 5
  minutes late in a live test).
- **The window-end message says when the car's battery reading is old.** A
  sleeping car stops reporting while it charges, so instead of "paused at 67%"
  it now says the car last reported 67% some minutes ago and is likely higher.
- **A charge the assistant didn't start is no longer stopped after a failed
  night.** The failed start left it believing the next charge was its own, so
  a daytime charge was stopped as "outside the window".
- **The restart safety net no longer misfires right after its own stop.** HA's
  status lags a few seconds, so "still charging" just after a stop looked like
  a restart; it now needs the charger seen idle first.
- **Schedules on pre-6.11 Pulsar Plus firmware (#13 follow-up, field report
  from a Pulsar Plus Socket on 6.7.43):**
  - Slot 0 can be edited when the charger reports a schedule there. New
    schedules still never go in slot 0 (it corrupts schedules on a 6.7.41 Plus).
  - Legacy writes and deletes are read back. Some chargers accept a write to an
    empty slot and silently drop it; that's now a clear error ("create new
    schedules in the Wallbox app") instead of a false success.
  - `import_native_schedules` shows `max_current` as not reported when the
    charger returns a meaningless value (below 6 A).
- **Schedules on the original (no-WiFi) Pulsar.** `set_schedule`,
  `delete_schedule` and `import_native_schedules` now work there, using its own
  format decoded from a Bluetooth capture of the Wallbox app (esp32-wallbox#68):
  four slots (0 to 3), each read separately, written as a 12-character
  `w_sch`, and read back to confirm. It has no per-schedule current or energy
  limit, so `max_current` and `energy_target_kwh` are ignored there.
- **`set_schedule` right after `import_native_schedules` no longer fails** with
  "isn't a Wallbox Gateway charger". Saving the imported snapshot reloaded the
  integration; stored data now doesn't, and the schedule services wait up to
  5 s for a reload that's in progress.
- **No more `DeviceEntry.config_entries` deprecation warning** (HA 2026.10+);
  older Home Assistant versions keep working.

## [0.37.4] - 2026-10-26

### Fixed
- **`set_schedule` and `delete_schedule` work on pre-6.11 Pulsar Plus firmware
  (#13).** Pulsar Plus units on the 6.7.x firmware branch (the latest some
  hardware revisions get) have no `s_sch` / `clr_sch` and rejected every
  schedule write with "No dispatch method found". The services now fall back
  to the legacy `w_sch` the gateway dashboard already uses there. On this
  firmware:
  - schedule slots are 1 to 4; slot 0 is refused because writing it corrupts
    schedules on these chargers. Without a `sid`, the first free slot is used.
  - `enabled`, `max_current` and `energy_target_kwh` don't exist and are ignored.
- **Chargers above 32 A (US Pulsar Plus, 40 A / 48 A) are no longer held to
  32 A anywhere in the integration.** #39 fixed only the max-current slider.
  The Charge Assistant (solar / dynamic current), its min and max current
  options, `set_schedule`'s `max_current` and the internal current command all
  still capped at 32 A. They now all use the charger's own reported limit
  (`max_available_current`, 32 A if not reported), which also respects an
  installer limit below 32 A. `set_schedule` without `max_current` now uses the
  charger's full limit, and a value above it is rejected with a clear error.
- **The schedule arbiter no longer counts a refused write as done.** It now
  retries on the next poll. On firmware with no `s_sch` it logs once that it
  can't pause native schedules there, instead of retrying forever.

## [0.37.3] - 2026-10-26

### Fixed
- **Original Pulsar: a paused session showed as "Charging".** The charger
  status for the original (no-WiFi) Pulsar mapped status 4 to "Charging". On a
  real original Pulsar, status 4 is the paused, still-open session after a
  stop, so HA showed "Charging" with no power flowing. It now shows "Paused"
  (esp32-wallbox#68, tested by @stevenvanrossen-commits).

## [0.37.2] - 2026-10-25

### Fixed
- **A stop from Home Assistant no longer restarts by itself a few minutes later
  (#67, Pulsar Plus).** The Charge Assistant's auto-resume un-pauses an idle,
  paused charger so its own Eco-Smart or schedule can take over again. Since
  0.37.0 the pause check reads the gateway's `schedule_paused`, which on a
  Pulsar Plus turns on after every ordinary stop. So when you stopped charging
  from your own automation, the integration un-paused it about 3 minutes later
  (then every 10), and a car that still wanted charge started charging again.
  Auto-resume and the "resume" release defaults now only un-pause when:
  - the charger has something native to hand back to (Eco-Smart or Full Green
    turned on, or an enabled native schedule), and
  - you didn't just stop it yourself with the integration's Charging switch.
    That stop holds off the un-pause for 12 hours, or until charging starts
    again or the car is unplugged.
  If you used the workaround (`auto_resume_eco: false`, `release_default: keep`)
  you can keep it or remove it; both work.

## [0.37.0] - 2026-10-06

### Fixed
- **MAX Pro: the charger no longer gets stuck paused after a managed charge.**
  The Charge Assistant's pause check read `r_dat.gen`, which on a MAX Pro is
  accumulated green energy, not the manual-override flag. At night (gen=0) it
  wrongly decided "not paused", so the finish-time hand-back never fired and the
  charger sat paused with its own Solar / schedule loops held off — you had to
  un-pause it by hand before native solar could run. It now reads the gateway's
  authoritative `schedule_paused` (r_lse.control_mode == 1), the same signal the
  schedule_paused binary_sensor already uses, falling back to `gen` only on old
  gateway builds that don't emit it.

### Added
- **Hand back to native solar (target mode).** New option that treats the SOC
  target as an overnight *grid floor* rather than a hard cap: once the
  assistant's own top-up reaches it, control hands straight back to the
  charger's native Eco-Smart solar so free surplus keeps filling the pack (to
  100%) through the day. It never stops a charge it didn't start, so native
  solar is left to run. Pairs naturally with the commute floor — cheap grid to
  the commute minimum overnight, free solar for everything else. Needs a charger
  with native Eco-Smart; off by default (the target stays a hard cap).
- **Periodic battery-balance charge (target mode).** Optionally lift the target
  to 100% (configurable) once every N days (default 7) for LFP cell rebalancing
  and SOC recalibration, charging to the everyday floor on all other nights. The
  clock starts the day you enable it (so turning it on never triggers a surprise
  immediate full charge — the first balance lands one interval later), and the
  last balance date is persisted out-of-band so it survives restarts.

## [0.36.2] - 2026-09-13

### Fixed
- **A brief gateway stall no longer flaps every entity to `unavailable`.** The
  gateway can stall a critical read (`/api/status` / `/api/charger`) for a few
  seconds under transient pressure — e.g. a periodic charger event on the Plus
  Bluetooth path briefly starving the HTTP server. At a 10 s poll that is a
  single failed cycle, and the coordinator used to mark the whole device
  unavailable for it. It now rides through up to two consecutive critical
  failures using the last-good data, and only marks the device unavailable once
  the failures persist (~30 s) — a real outage still surfaces quickly. This is
  independent of the gateway firmware fixes for the underlying stall; it keeps
  the entities steady regardless of the cause.

## [0.36.1] - 2026-09-08

### Added
- **Charger status code 19 is now labelled "Connected — no current"** instead of
  falling back to `unknown` (#9 follow-up). It's the cable-connected-but-not-yet-
  drawing precursor state; two users independently confirmed it always coincided
  with car-connected + not-charging, resolving into the real state moments later.

## [0.36.0] - 2026-09-08

### Fixed
- **A timeout on `/api/charge_log` no longer marks the whole device unavailable
  (#8).** All six HTTP endpoints were gathered as a unit, so one slow endpoint
  raised out of the gather and took every entity down for the cycle — including
  sensors whose own endpoint had answered fine. Charger status, power, current
  and session sensors flapped to unavailable roughly hourly, breaking history
  graphs and state-dependent automations. `/api/status` and `/api/charger` are
  now the only critical reads; the rest degrade to their previous value and the
  device stays available. Auth failures still trigger reauth from any endpoint,
  and cancellation during teardown is re-raised rather than swallowed.
- **`/api/charge_log` no longer rides the main poll tick (#8).** The gateway
  assembles it over BLE, so it costs ~1.3 s on top of the cycle and occasionally
  far more. It now polls on its own ~5-minute wall-clock cadence (derived from
  the configured poll interval, so it holds at any tick rate) with a 12 s
  timeout instead of 4 s. Cost and savings sensors are unaffected — they read
  completed intervals.
- **Repeated endpoint failures are logged once per endpoint and error type**
  rather than on every poll, with the repeats at DEBUG.
- **An unmapped charger status code no longer breaks the status sensor or
  floods the log (#9).** `charger_status` is an ENUM sensor, so a code outside
  `STATUS_CODES` produced the free-text state `"Code 19"`, which HA rejects with
  a `ValueError` on *every* state write — one user logged 3,659 tracebacks in 12
  hours, with the sensor unusable for the whole charging session. Unknown codes
  now degrade to `unknown`, are logged once per code per restart with a pointer
  to the issue tracker, and the raw value is exposed as a `status_code`
  attribute so it stays visible and reportable.
- **`GatewayUnreachable` timeout messages name the underlying exception class
  and the budget that was exceeded (#8)**, so a connect timeout and a read
  timeout are distinguishable in a user's log.

### Added
- `resilience.py` — pure, HA-free decision helpers behind the above (partial
  update partitioning, slow-cadence gating, once-per-key logging, unmapped enum
  fallback), covered by `tests/test_resilience.py` (24 cases).

## [0.35.1] - 2026-08-29

### Fixed
- **"Plug-In Reminder" binary sensor was mistimed for local-midnight schedules.**
  It read the firmware's `plug_reminder`, which is computed against the UTC
  next-charge and so fired a day off. The coordinator now recomputes it against
  the timezone-correct next charge (due within the lead window AND the car isn't
  connected), using `rem_lead` + `car_connected` from `/api/status`, and the
  sensor prefers that value — falling back to the firmware flag on older gateways
  that don't expose `rem_lead`. Covered by new `test_next_charge` cases.

## [0.35.0] - 2026-08-29

### Fixed
- **"Next Scheduled Charge" sensor showed the wrong day for local-midnight
  schedules.** The charger stores a schedule's `days` as the *local* weekday but
  its `start` as a UTC time, so a Sydney "Sunday 00:00" schedule (14:00 UTC) was
  reported by the firmware — and shown by the sensor — a day late ("Monday"). The
  integration now recomputes the next charge in the charger's own timezone using
  `zoneinfo` (seeded by the charger's `g_tzn` zone — no hard-coded offsets),
  reading the native schedules (`r_schs`) on the existing slow-poll cadence. It
  falls back to the firmware value until the schedules/timezone are read. Covered
  by a new pure-logic test suite (`test_next_charge`, incl. a DST case).

## [0.34.0] - 2026-08-21

### Added
- **Solar-by-day + native-schedule-by-night coexistence (#152).** In **Solar**
  mode you can now keep the charger's OWN off-peak schedule running at night
  while Home Assistant does daytime solar-surplus charging. Set a daytime window
  and turn on *"Keep my charger's own night schedule"*: the integration only
  pauses native schedules that overlap your daytime hours — a night off-peak
  schedule keeps running on the charger itself (so you still get a cheap night
  charge even if HA is offline). Outside the window the solar loop stands down,
  so it never interrupts the native night charge. **Opt-in — off by default**, so
  it changes nothing until you enable it. Configure it in the integration's Solar
  options, or with add-on v0.54.0 for the toggle in the add-on GUI.

## [0.33.1] - 2026-08-21

### Fixed
- **Firmware OTA from HA no longer fails with "no firmware asset for board".**
  A gateway flashed with `pio run -e ota` reports `board="ota"` (the PlatformIO
  env name), which matched no release asset. The Update entity now remaps the
  known `ota` alias to its real target (`esp32s3`, which that env builds) so OTA
  works. An *unrecognised* board with no matching asset now returns nothing
  rather than guessing — it will never hand a classic ESP32-WROOM an esp32s3
  image. (Firmware fix incoming so freshly flashed gateways report the real
  board and self-correct.)

## [0.33.0] - 2026-08-16

### Added
- **Charging savings sensors.** Four new sensors surface what smart/solar
  charging saves you: *Charging savings (7 days)* and *(this month)* (total),
  plus *Solar savings (this month)* and *Off-peak savings (this month)* — so
  savings now flow into HA statistics, the Energy dashboard, and automations
  (previously savings existed only in the add-on's browser UI). Populated once a
  tariff is set in the add-on; the savings baseline the add-on mirrors is used
  (default: vs the day's average rate).
- **Feed-in / export tariff.** Solar self-consumed for charging is now valued
  net of the feed-in/export rate (`tariff.feedIn`, set in the add-on) — the
  export income given up by charging instead of exporting. Defaults to 0, so
  without an export rate the solar value is the full avoided-grid cost, as
  before. The `baseline` config is allow-listed through the `set_config` bridge.

## [0.32.0] - 2026-08-16

### Fixed
- **Eco-Smart mode select now blends grid power correctly (#38).** "Eco Smart"
  was writing `esm=2`, a value that isn't part of Wallbox's eco_smart API — the
  charger ignored it and behaved like Full Green (never importing grid). The
  documented enum is `esm 0 = Eco (solar + grid)`, `esm 1 = Full Green`, with
  the master on/off carried by the separate `ese` flag. The select now maps
  Disabled → `ese 0`, Full Green → `esm 1`, Eco Smart → `esm 0`, and reads the
  current mode back from `(active, esm)` so it round-trips.
- **Max current slider no longer capped at 32 A (#39).** A 40 A charger (e.g. a
  USA Pulsar Plus at a 40 A hardware limit) can now be set above 32 A. The
  slider's maximum follows the charger's own `max_available_current`, falling
  back to 32 A when the charger doesn't report one.

## [0.31.1] - 2026-08-10

### Fixed
- **Lock switch now reflects lock/unlock made anywhere** — the Lock switch
  now reads the gateway's direct `chg_lock_state` (refreshed every poll on
  firmware >= 3.2.4), so locking or unlocking from the gateway web UI, the
  Wallbox app, or the charger itself is mirrored into Home Assistant within
  one poll. Previously the switch inferred lock state from `charger_status==6`,
  which only held while the charger was otherwise idle and lagged external
  changes. Older firmware (which reports `chg_lock_state = -1`) transparently
  falls back to the previous heuristic. Reported on the HA forum.

## [0.31.0] - 2026-07-31

### Added
- **Effective charge target sensor** — a new sensor showing the single SOC
  target the Charge Assistant is actually charging toward right now, after
  folding in the fixed / commute / trip / unknown-hold hierarchy. Attributes
  explain which input won (`source`), the active car, and the departure
  deadline. Unavailable unless the active strategy charges to a target
  (Smart charge / Smart+Solar), so it never advertises a target nothing honours.
- **Vehicles editor in the Options flow** — map the cars this charger charges
  natively (Configure → Vehicles): add / edit / remove a vehicle with its name,
  battery capacity, battery-level sensor, and commute-learning source. The
  Add-on remains the richer editor; this is the self-serve path without it.

### Changed
- **Hardened the `set_config` bridge** the Add-on writes through: the accepted-
  key allow-list is now a single, unit-tested function. Unknown top-level keys
  are ignored (nest new settings under `charge_assistant`); the Charge Assistant
  config is always replaced wholesale, never merged key-by-key. No behaviour
  change for valid input.

## [0.30.0] - 2026-07-30

### Fixed
- **Orphaned gateway devices can now be deleted from the UI.** A leftover
  "gateway instance" could be disabled but not removed because the integration
  never implemented Home Assistant's device-removal hook — so HA showed no
  Delete button (reported on the HA forum). Orphans arise when a device was
  first created
  keyed by the config entry_id (the fallback used before the charger serial is
  known) and then re-homed to a serial-keyed device once the serial appeared.
  The integration now allows deleting any stale device while refusing the live
  one, so the working device can't be removed by mistake.

## [0.29.0] - 2026-07-11

### Added
- **Gateway temperature** diagnostic sensor — the ESP32-S3 internal die
  temperature (°C), for spotting thermal stress (hot enclosure/garage) and
  correlating crashes with heat. Mirrors the MQTT "Gateway Temperature" entity.
  Shows *unavailable* on gateway hardware without a real internal sensor
  (classic ESP32). Requires gateway fw ≥ v3.2.0 (chip_temp in /api/status).

### Changed
- **Gateway polling rate-shaped to stop overloading the BLE pipeline.** The
  coordinator issued ~9 concurrent `action=bapi` passthroughs every poll cycle —
  each a live BLE round-trip on the gateway — which kept the gateway's command
  pipeline saturated (token-bucket 429 storm + a contributor to the gateway's
  `task-watchdog` reboots). Now only the live reads (`r_dca`/`r_not`/`r_lse`)
  run every cycle; the rarely-changing config reads (`g_alo`/`g_ecos`/`g_psh`/
  `g_phsw`/`g_tzn`/`g_halocfg`) refresh every 6th cycle (and always on the first
  cycle). Skipped cycles carry the prior value forward — no entity flapping.

### Fixed
- **`schedule_paused` binary sensor now actually works.** It read `r_dat.gen`
  from `/api/status`, which never contained a `gen` field — so it was always
  `off`. It now reads the gateway's authoritative `schedule_paused` flag
  (firmware computes it from `r_lse.control_mode == 1`, per-model — `gen` is green
  energy on the MAX Pro, not an override flag). Requires gateway fw ≥ v3.2.0-rc.4.
- Corrected the `reboot_gateway` button's docstring (it still claimed the feature
  was deferred; it has shipped since fw v3.2 beta.8).

## [0.28.2] - 2026-07-10

### Fixed
- **Release-default enforcer now defers to an add-on-owned charge** (code-review
  fix). It treated `owner=="addon"` as "us" and would act, even though everywhere
  else the integration defers to a non-integration owner — so with the resume_eco
  default it could hand control back from an add-on-owned charge. It now only ever
  acts while the **integration** owns control (the add-on is just a config layer).
- **Auto-efficiency no longer silently switches existing users.** The odometer
  efficiency stays **Fixed** for any install that already has a fixed
  `commute_efficiency` value; Auto is the default only for a *new* config (no
  fixed value) with the inputs to learn (odometer + SOC + battery).
- **House current (L1)** is now enabled by default (was hidden) and renders at 1
  decimal place, consistent with the new L2/L3 phase sensors.
- Auto-efficiency no longer reads the odometer history **twice** per learn refresh.

## [0.28.1] - 2026-07-10

### Fixed
- Hassfest (CI) validation: declared the `http` dependency + `recorder`
  after-dependency in the manifest, and removed HTML (`<gateway-ip>`) from the
  "not_control_owner" repair-issue text. No functional change from 0.28.0.

## [0.28.0] - 2026-07-10

### Added
- **Self-learning commute efficiency (kWh/100km).** The odometer commute source
  no longer needs a hand-entered efficiency guess — it can now:
  - **Auto** (new default when odometer + SOC + battery are all set): learn your
    real kWh/100km from actual driving (SOC-drop × battery capacity over the
    odometer distance across the learning window). Self-calibrates for season,
    driving style, etc.
  - **Sensor**: read a consumption/efficiency sensor from your car integration.
  - **Fixed**: the manually entered value (previous behaviour), used as the
    fallback whenever Sensor/Auto can't produce a value.
  New keys `commute_efficiency_source` / `commute_efficiency_entity`. (Add-on
  picker for choosing the source lands in a following add-on release; until then
  it auto-selects sensibly.)

## [0.27.0] - 2026-07-10

### Fixed
- **Plug-in reminder spam.** The arrival / lead / nightly / tariff reminders had
  no cooldown, so a flappy presence entity (a phone `device_tracker` bouncing
  `home → away → home`, common with GPS/Wi-Fi) fired a fresh notification on
  every re-arrival — e.g. three notifications within the same minute. A
  30-minute cooldown now gates brand-new reminders (the escalation cycle is
  still the intended re-nudge). The cooldown resets when the car is next seen
  plugged in, so a genuinely new unplugged episode still nudges promptly.

## [0.26.0] - 2026-07-10

### Changed
- **The Charge Assistant's "return to a default when it stops controlling" now
  defaults to _resume_ (Eco-Smart / Solar) instead of doing nothing.** When the
  integration/add-on has owned charging and then stops managing it (a mode was
  turned off, or a stray/leftover start left it running), the charger is handed
  back to its **own** control — un-paused so its schedule + solar loops take back
  over. Previously the default was "keep" (do nothing), which could leave a
  charge running with nothing watching it. This only ever acts on charges the
  integration/add-on owned — manual and native-schedule charges are never
  touched. Verified end-to-end on hardware (owner=integration + charging →
  handed back after the 3-min grace).
- Degrades gracefully on chargers **without** solar: the un-pause still resumes
  the charger's schedule; the Eco-Smart mode restore is simply a no-op. So the
  new default is safe on every charger, not just solar-equipped ones.
- Add-on Charge Assistant page: the handback dropdown now defaults to **Resume
  Eco-Smart / Solar**, and the option labels clarify that *Resume* hands the
  charger back to its own schedule/solar while *Stop* leaves it idle/paused.

## [0.25.0] - 2026-07-10

### Added
- **Per-phase mains voltage + house current sensors** (`Mains voltage L2/L3`,
  `House current L2/L3`), matching the per-phase Grid power L1/L2/L3 already
  present — so an EM340 / 3-phase Power-Boost meter now exposes full per-phase
  voltage, current and power in the integration, at parity with MQTT discovery.
  Diagnostic category, meter-gated (hidden when no meter is fitted); L2/L3 read
  0 on single-phase.

### Fixed
- **House current was reading ~10× too high.** The meter's per-phase current
  (`r_dca` `c1..c3`) is reported in **deci-amps**; the firmware's MQTT templates
  divide by 10, but the integration was surfacing the raw value as amps. It is
  now scaled correctly (e.g. a 16 A load reads `16.0 A`, not `160 A`), so the
  integration's House current matches the MQTT/dashboard value.

## [0.24.0] - 2026-07-07

### Added
- **"Return to a default when the Assistant/Add-on stops controlling."** A new
  option (Charge Assistant page) for what the charger should do once the
  integration/add-on has been the control owner but is no longer actively
  managing charging — e.g. an acting mode was turned off, or a stray/leftover
  start left it charging with nothing watching it:
  - **Leave as-is** (default — unchanged behaviour)
  - **Stop charging** — stop and hand control back
  - **Resume the charger's own schedule**
  - **Resume Eco-Smart / Solar**

  It only ever acts while the gateway still credits the integration/add-on as
  owner, so a **manual** start or a **native-schedule** charge is never touched.
  Prevents a charge being left running outside any window when nothing is
  managing it. (The charger's own schedule *enable* flags are already restored
  automatically when an acting mode hands back — this adds the charging-state
  half.)

## [0.23.3] - 2026-07-05

### Fixed
- **"Max current" number (and the Controls card slider) no longer reads
  "unknown".** The settable max-current entity only read `charger_status.cm` /
  `realtime.ic`, which some chargers (Pulsar Plus/MAX firmware) don't report —
  leaving the setpoint blank even though the *sensor* showed a value. It now
  falls back to `r_dat.cur` — the active max current the dashboard and the
  max_charging_current sensor use — so it's populated everywhere. (Same #75-class
  field gap; found while verifying the native Controls card on real hardware.)

## [0.23.2] - 2026-07-05

### Fixed
- **Firmware "Install" (OTA from HA) no longer shows a bogus error.** The gateway
  reboots into the new image right after accepting the upload, so its HTTP
  response is often empty or the connection drops. The client tried to parse
  that as JSON and raised *"unexpected character: line 1 column 1 (char 0)"* —
  on a flash that had actually **succeeded** (the update then "disappears"
  because the gateway is now up to date). A 2xx is now treated as success without
  parsing the body.
- **Energy sensors no longer spam the log.** "Green energy (session)" and
  "Grid energy (session)" were declared `state_class: measurement`, which HA
  rejects for the `energy` device class — now `total_increasing` (they reset per
  session; HA handles the reset). "Last charge burst" is a per-burst snapshot, so
  it now carries no `state_class` (neither measurement nor total_increasing fits).
  Independently reported and fixed by [@xtux77](https://github.com/xtux77)
  (#2, PR #3) — the fix here matches theirs.

### Added
- **Test guard:** a suite check validates every sensor's `device_class` /
  `state_class` combination against HA's own rules, so this class of bug can't
  ship again.

## [0.23.1] - 2026-07-05

### Fixed
- **"Max charging current" now appears for users who already had the
  integration.** v0.22.1 enabled the sensor by default, but Home Assistant does
  **not** retroactively enable an entity that was already registered as disabled
  under an older version — so existing users still didn't see it (andypnz, forum
  #75). The integration now re-enables it on update **only if it was disabled by
  the integration's old default** — a deliberate manual disable is left alone.
  (Fresh installs were already fine.)

## [0.23.0] - 2026-07-05

### Added
- **Native Lovelace cards.** Four custom cards ship with the integration and are
  **auto-registered** — no manual resource setup — so they show up in the card
  picker as soon as you update:
  - **Wallbox Energy Flow** (`custom:wallbox-energy-flow`) — the Solar/Grid →
    Vehicle live power-flow visual.
  - **Wallbox Controls** (`custom:wallbox-controls`) — Start/Stop, max-current
    slider, Solar-charging toggle, Resume schedule.
  - **Wallbox Status** (`custom:wallbox-status`) — charger state + quick stats
    (power / session kWh / max current).
  - **Wallbox Session** (`custom:wallbox-sessions`) — session energy with a
    solar-vs-grid split.

  Each card auto-finds your Wallbox device (or takes `device:` for multi-charger
  setups) and resolves its entities, so no entity wiring is needed. The bundle is
  version-stamped, so a browser refresh picks up new versions after an upgrade.

## [0.22.1] - 2026-07-05

### Fixed
- **"Max charging current" sensor now shows up and populates on all chargers.**
  It was disabled by default (so it never appeared unless you went hunting for
  it in the entity registry) **and** it read only `r_sta.max_charging_current`,
  which some chargers — e.g. the Pulsar Plus — don't report, leaving it blank
  even when enabled. It's now **enabled by default** (matching the dashboard and
  MQTT discovery, which both surface it) and falls back to `r_dat.cur` — the
  same active max-current value the dashboard shows — when `r_sta` omits the
  field. (andypnz, forum #75)

## [0.22.0] - 2026-07-05

### Added
- **"Solar charging" on/off switch.** A convenience switch over the charger's
  native Eco-Smart: **on** turns solar charging on (restoring the last flavour it
  was in — Full Green or Eco Smart — else defaulting to **Full Green**), **off**
  sets Eco-Smart to **Disabled**. It reports *on* whenever the charger is in a
  solar mode (Full Green / Eco Smart) and *off* when Disabled/unknown. The
  existing **Eco Smart mode** select still picks the flavour; both read the same
  eco mode so they stay consistent. No-ops on chargers without Eco-Smart.
- **"When a managed charge finishes" Eco-Smart preference** (Charge Assistant,
  *Solar* and *Smart + Solar* option steps). Instead of only un-pausing the
  charger (which returns it to whatever mode was already set), you can now force
  a chosen native mode after a managed charge: **Keep current mode** (default —
  unchanged behaviour), **Full Green**, **Eco Smart**, or **Disabled**. Only
  applied when the charger actually exposes native Eco-Smart; the default is a
  no-op so existing behaviour is preserved exactly.

## [0.21.0] - 2026-07-05

### Added
- **Capability-aware solar — use the charger's native Eco-Smart when it has it,
  emulate it when it doesn't.** In *Solar* and *Smart + Solar* modes the Charge
  Assistant now detects whether the charger exposes a built-in Eco-Smart feature
  (BAPI `g_ecos`/`s_ecos`):
  - **Has it →** the assistant *defers* to it — it sets the right native mode
    (*Solar* → **Full Green** / solar-only; *Smart + Solar* → **Eco Smart** /
    solar + grid top-up) and lets the charger follow the surplus itself, with no
    Home-Assistant start/stop churn. Writes are idempotent (only on a real mode
    change), so it never spams `s_ecos`.
  - **Lacks it →** Home Assistant *emulates* it, following your solar surplus and
    **modulating the charge current** (dynamic follow is now the default while
    emulating, so it's as smooth as the native feature) instead of crude on/off.
  - New option **"Use the charger's built-in Eco-Smart when available"**
    (`solar_use_native`, default on) on both the Solar and Smart + Solar steps.
    Turn it off to force Home-Assistant emulation even on a capable charger; an
    explicit dynamic-current = off still forces plain on/off.

## [0.20.3] - 2026-07-05

### Fixed
- **Smart + Solar no longer flaps the charger (and spams "charging from solar"
  notifications).** When grabbing spare solar above the SOC target, availability
  used a single raw threshold, so surplus hovering around it started/stopped the
  charge every minute — and every restart re-sent the notification, which looked
  like it was saying "charging" right after a stop. It now uses the same
  **hysteresis (start/stop dead-band) + debounce** as pure Solar mode, so it
  holds state instead of flapping.
- **Clearer stop message:** when it stops because the solar surplus ended while
  *above* your target, it now says "Solar surplus ended — stopped at X%" instead
  of wrongly claiming it "reached" the (lower) target.

## [0.20.2] - 2026-07-04

### Fixed
- **Charge Assistant no longer starts a charge when it shouldn't** (Smart + Solar
  mode). Two bugs let a *full* battery start a **grid** charge at **evening peak**:
  1. When the SOC sensor briefly read `unavailable` (common with some car
     integrations), an unknown SOC was treated as "below target", bypassing the
     "already at target, don't start" guard. Grid top-up now requires a **known,
     below-target SOC**; an unknown reading never initiates a grid charge (solar
     surplus can still start on its own).
  2. The **overrun** ("keep charging past the window") policy could *initiate* a
     fresh charge outside the cheap window, not just *extend* a running one. It
     now only extends an already-running charge — a below-target battery can no
     longer start at peak hours.
- **Wrong "cheap window" notification.** A start outside the window was hard-coded
  as "Charging started from the cheap window"; it now reflects the real reason
  (solar surplus / cheap window / grid outside window).

### Changed
- **Commute-target hierarchy is now clear and consistent.** The `commute_charge_target`
  sensor could show a value (e.g. 51%) that wasn't actually enforced (the fixed
  target was). Root cause: a per-car `commute_enabled: false` (stamped by the
  Add-on's car editor) silently shadowed the user's global commute toggle, and
  the sensor ignored the flag entirely. Now:
  - one shared resolver (`_commute_enabled`) drives **both** enforcement and the
    sensor, so the displayed target can never disagree with what's charged;
  - **single-car**: the global commute toggle is authoritative (a leaked per-car
    flag can't shadow it); **multi-car**: an explicit per-car opt-out is honoured;
  - the sensor reads **unavailable** when commute isn't active for the car;
  - reminder/plan text shows the **actual enforced** target (commute-adaptive /
    trip-adjusted), not just the fixed setting.

### Fixed
- **Firmware Install no longer shows a spurious error.** The install action
  blocked for the whole download + OTA + reboot, so Home Assistant's service
  call timed out and surfaced an error even though the flash succeeded. It now
  reports progress (`in_progress`) and does the post-reboot settle/refresh in
  the background, so the Install button returns promptly and the card reflects
  the new version once the gateway is back.

## [0.20.0] - 2026-07-04

### Added
- **Firmware Update entity** (requested by mo-harry / _Mike). Home Assistant now
  shows a gateway-firmware update in **Settings → Updates** when a new release is
  published, and installs it with one click — HA downloads the release `.bin`
  from GitHub and OTAs it to the gateway over the LAN (the gateway needs no
  internet). Manual-trigger only; never auto-installs. Picks the release by
  semantic version (GitHub's release list isn't version-ordered) and the `.bin`
  asset matching the gateway's build target (`board` from `/api/status`, falling
  back to `esp32s3`). Shows the changelog as release notes.
- **Update channel option** (Configure → *Firmware updates*): **Beta** (default,
  includes pre-releases — the current 3.2 line) or **Stable** (full releases
  only). The options flow now opens on a menu: *Charge Assistant* or
  *Firmware updates*.

## [0.19.0] - 2026-07-03

### Added
- **Halo LED control** (requested by _Mike). Two new entities, read from
  `g_halocfg` and written via `s_halocfg` (each write preserves the other
  fields):
  - **`switch.halo_standby`** — dim-the-ring-when-idle on/off.
  - **`number.halo_brightness`** — LED brightness 0–100 %.
  Verified end-to-end on real hardware (read + non-destructive write round-trip).

## [0.18.2] - 2026-07-03

### Fixed
- **Coordinator crash when the gateway returns an empty status cache.** On a
  fresh boot or a marginal BLE link the gateway can return `{"status": null,
  "realtime": null}`, and `.get("status", {})` returns `None` (not the default),
  so the nested `.get("r")` raised `AttributeError: 'NoneType' object has no
  attribute 'get'` — taking down the **entire** coordinator and making every
  entity unavailable (looked like "the integration won't connect"). Now guarded
  with `or {}`. (#20, reported by _Mike)

## [0.18.1] - 2026-07-03

### Added
- **Gateway-firmware compatibility warning.** The coordinator reads `gw_fw` from
  `/api/status` (firmware v3.2.0-beta.8+) and logs a one-time warning when the
  gateway firmware is older than **v3.0.0** — below which older firmware can
  leave entities blank. Closes the firmware ⇄ integration compatibility axis.

## [0.18.0] - 2026-07-02

First **stable** release of the Charge Assistant config bridge + multi-vehicle
work that shipped through the 0.18.0b1–b15 betas. Promoted to stable so it's
available on the HACS default channel (no pre-release toggle needed) — the
Add-on's Charge Assistant page needs the `get_config`/`set_config` services this
release exposes.

### Compatibility
- Pairs with the **Wallbox Gateway Add-on ≥ 0.40.0**. The Add-on will tell you to
  update if it finds this integration older than 0.18.0.

### Summary (since 0.14.x stable)
- **Charge Assistant config bridge:** `get_config` / `set_config` services so the
  Add-on GUI can read and write the integration's options (Charge Assistant +
  tunables) and reload.
- **Multi-vehicle charging** (advisory EDF scheduler): profiles, plugged-in
  identity, per-car targets, unknown-car policy.
- **Commute-based adaptive target** + projected-SOC, cost/charge-log sensors,
  and the composable Charge Assistant (window + strategy modules).

## [0.18.0b15] - 2026-06-28

### Fixed
- **Multi-car identity: SOC-rise auto-confirm now runs every coordinator tick**
  instead of a single 4-minute check. A slow / big-battery car (where SOC hadn't
  risen ≥1% by the 4-min mark) no longer gets stuck "uncertain" and capped at the
  conservative target for the whole session — it confirms as soon as its SOC rises.
- **Identity confidence resets to confident on unplug** (was left "uncertain", so
  a between-sessions manual charge on the sticky car could wrongly hit the cap).
- **Commute learner: stamp the 1-hour throttle even when a recorder read fails**,
  so a recorder error can't re-dispatch the history read every tick.

## [0.18.0b14] - 2026-06-28

### Added
- **`unknown_car` policy** — what to do while the plugged-in car is still a guess
  (before you confirm / SOC-rise settles): **conservative** (default) charges only
  to the lowest target across cars so an unknown car is never over-charged;
  **ask** holds off auto-start (target = current SOC) until confirmed; **assume**
  acts on the best guess immediately. Identity confidence resets on each plug-in
  and clears when you confirm (tap) or the SOC-rise auto-confirms. Selectable in
  the options flow (and the add-on Vehicles card).

## [0.18.0b13] - 2026-06-28

### Added
- **"Plug in car X" nudge.** When the cable is free and a car needs charge, an
  actionable notification names which car to plug in (gated on "home",
  anti-spammed: 4h cooldown, re-armed when the recommended car changes).
- **Cheap-window feasibility.** "Plug in next" now carries `feasible`,
  `needed_hours`, `available_hours` and a `feasibility_note` — e.g. *"~10h needed
  but only ~6h before departure — prioritising BYD"* — when the cars' must-haves
  can't all fit the cheap window before the earliest departure (one cable =
  charge times add up).
- `examples/lovelace-commute-card.yaml` now surfaces **On the cable** + **Plug in
  next** (with reason + feasibility warning) when ≥2 cars are configured.

## [0.18.0b12] - 2026-06-28

### Added
- **Multi-vehicle recommendation (P3) — "Plug in next" sensor.** Ranks the cars
  by urgency (lowest days-to-reserve / "won't make it" first, then biggest
  deficit) and names the most-urgent car that still needs charge and isn't
  already on the cable — i.e. which one to plug in next (or swap to). Attributes:
  a friendly `reason` + a `ranked` per-car table (soc / target / deficit /
  days-until-reserve). None when nothing needs charge or single-car.

## [0.18.0b11] - 2026-06-28

### Added
- **Multi-vehicle identity (P2a) — confirm-on-plug.** With ≥2 cars configured,
  a plug-in (`car_connected` rising edge) starts the identity flow: it guesses
  the car (a car whose **SOC is rising** = the one charging; else the most-urgent
  car by days-to-reserve / lowest SOC; else the sticky last car) and sends an
  actionable **"Which car is charging?"** notification — one tap confirms or
  corrects. If you don't reply, the **SOC-rise auto-confirms** after a few
  minutes. The chosen car becomes the active car and the per-car target /
  commute / projection all apply to it.
- **Active vehicle** sensor — which mapped car is on the cable now (single-car:
  unknown). The confirmed car is sticky for the session.

## [0.18.0b10] - 2026-06-28

### Added
- **Multi-vehicle foundation (P1).** The learner / commute target / projected-SOC
  now resolve against the *active* car (the one on the cable) via car profiles
  (`cars` list + `active_car`). Each profile carries its own
  soc_entity/battery_kwh/target/commute settings; anything unset falls back to
  the top-level keys, so **single-car configs are unchanged**. Per-car learner
  cache. (Config UI in add-on 0.37.0; identity/recommendation engine next.)

## [0.18.0b9] - 2026-06-28

### Added
- **Projected SOC after a day's driving** sensor — a forward-looking "will I make
  it?" insight: `current SOC − learned daily-use% × 1 day`, floored at 0. Shown
  even when commute mode is off. Attributes: `daily_use_pct`,
  `days_until_reserve` (how many days of driving until you hit the reserve floor
  with no charging), and `below_reserve_tomorrow`.

## [0.18.0b8] - 2026-06-28

### Added
- **Commute learner "learn from" source.** The adaptive target can now be based
  on what you actually drive, not just what the charger delivered:
  - **Charger energy** (default, unchanged) — energy the wallbox delivered/day;
    no car integration needed.
  - **Car odometer + efficiency** — reads a total-km sensor's recorder history,
    computes km/day, ×efficiency (kWh/100km, default 18). Distance-true and still
    counts driving when you charge elsewhere.
  - **Car battery-level (SOC)** — reads the SOC sensor's history and sums the
    daily drops (driving), ×battery capacity.
  History-backed sources are read off the recorder on a throttled 1-hour refresh
  and cached, so the target math stays synchronous; they degrade gracefully to
  the fixed target if the recorder/entity isn't available.

## [0.18.0b7] - 2026-06-28

### Added
- **Commute-based adaptive target.** Turn it on under the Target-charge mode and
  the assistant learns how much you actually drive — from the firmware's real
  charge-log (energy added per day ≈ energy driven) — and sizes the SOC target to
  it automatically: `reserve + avg_daily_use × cover_days + margin`, clamped to
  `[30%, your everyday target]`. An overnight cheap-window charge then tops up
  just enough for the commute (plus a margin) instead of always filling to a
  fixed number. Tunables (all optional): floor (`commute_reserve_pct`, default
  20), margin (`commute_margin_pct`, default 10), days-to-cover
  (`commute_cover_days`, default 1) and the learning window
  (`commute_window_days`, default 7).
- Two new sensors: **Daily use (average)** (kWh/day, learned) and **Commute
  charge target** (%, what it would charge to) — shown even when commute mode is
  off, as advice.

## [0.18.0b6] - 2026-06-28

### Added
- **Auto-resume Eco-Smart / native schedule after a manual charge** (on by
  default; opt-out in the add-on's Integration settings). A manual/owner start
  pauses Eco-Smart (`gen != 0`); when the charge then stops and the charger is
  left paused + idle, the integration clears the override (`action=resume`) so the
  charger's own Solar + schedule loops take back over — no need to tap "Resume
  schedule". Only runs when the integration isn't the active controller, debounced
  ~3 min and rate-limited so it never spams. New top-level option `auto_resume_eco`.

## [0.18.0b5] - 2026-06-27

### Fixed
- **Solar charging got stuck after a stop and wouldn't re-charge when surplus
  returned.** The Solar / Smart-Solar stops no longer "hand back" to the
  charger's native control (a `resume` that left it stuck). The assistant now
  keeps control and simply restarts on the next solar tick — so when surplus
  comes back, it charges again. (Target-mode finish still hands back, unchanged.)

### Changed
- **"Solar available" reminder won't spam.** Even as surplus flaps up and down
  (passing clouds), the nudge fires at most once every 4 hours. The
  notification's **Skip** button still dismisses it for the rest of the day, and
  **Snooze** holds it for an hour.

## [0.18.0b4] - 2026-06-27

### Added
- **"Solar available" plug-in reminder** — a new reminder trigger that nudges you
  to plug in when there's spare solar and the car is unplugged, so you don't waste
  free surplus. Uses your existing solar/surplus source; fires once on the rising
  edge (re-arms when surplus drops). Configurable threshold (`solar_remind_kw`).
- **"Only when home" condition** (`home_entity`) — an optional presence
  entity (person/device_tracker) that must be `home` for any reminder to fire.
  Pairs with the solar reminder ("plug in for free solar, but only when I'm home").

## [0.18.0b3] - 2026-06-27

### Added
- **"Solar can fill up to %" field** in the Smart + Solar options flow — the
  configurable ceiling for the new solar-past-target behaviour (`solar_max_soc`,
  default 100%). Lower it to protect the battery (e.g. 90%) while still letting
  free solar charge past the grid target.

## [0.18.0b2] - 2026-06-27

### Changed
- **Smart + Solar no longer caps free solar at the SOC target.** The SOC target
  now only stops *grid* top-up — when there's solar surplus the assistant keeps
  charging past the target (grabbing all the free energy), up to a solar ceiling
  (`solar_max_soc`, default 100%). Previously it stopped dead at 80% even with
  the sun pouring in, wasting surplus.

### Fixed
- **Hand back on stop.** When the Solar / Smart-Solar modes stop a charge (target
  reached, surplus gone), and when a target charge finishes, the assistant now
  clears any lingering Eco/schedule pause so the charger's own Solar + schedule
  control resumes — it no longer leaves the charger stuck "paused" and unable to
  charge from solar on its own.

## [0.18.0b1] - 2026-06-27

The cheap window now genuinely **bounds** a smart charge, and a forced start
holds against Eco-Smart. Prompted by a live "80% by 8am" charge that quietly did
nothing (departure just-in-time was waiting) and an earlier one that started then
got re-queued by the charger's Solar-Only Eco-Smart.

### Changed
- **The charging window now GOVERNS grid charging.** Previously, setting a
  departure time made the just-in-time logic *ignore* the window — so a
  "00:00–06:00, ready by 08:00" setup would charge ~04:54–07:50, two hours into
  peak. Now, when a window is enabled, the assistant charges *just-in-time to
  finish by the window END*, **stops at the window end**, and only pushes
  charging outside the cheap hours toward the departure deadline if you turn on
  **overrun** ("keep charging past the window") and/or **pre-start**. The window
  wins by default; the departure is the fallback, not the master.

### Added
- **Eco-Smart re-assert watchdog.** An owner-tagged start overrides the charger's
  Solar-Only / schedule pause (like a manual start in the official app), but some
  chargers re-queue it a beat later when there's no solar at night. The assistant
  now verifies the start actually held and re-asserts it (clearing the sticky
  Eco/schedule pause first) a few times before warning you — so a night grid
  charge sticks without you having to disable Eco-Smart.
- **`sensor.<name>_next_charge_start`** — a TIMESTAMP sensor showing *when* the
  assistant will next start charging, with `status` + `reason` attributes
  (charging now / at target / ready to start / when there's solar / off). So a
  just-in-time charge that's deliberately waiting reads as "starts ~03:54 to
  reach 80% by 06:00" instead of looking broken.

### Fixed
- **False "charger didn't accept Stop" alert at target.** The finish-verify
  checked too soon: after a Stop the charge power ramps down over several seconds
  and the coordinator only polls ~10s, so a normal stop still *looked* like
  charging and the verify warned even though it stopped. Now it requests a fresh
  reading, waits longer than a poll cycle (18s), and only treats a clearly-
  significant charge power (> 1 kW) as "ignored the Stop" — so a ramp-down tail /
  poll lag no longer false-alarms, while a charger that genuinely drops a Stop is
  still caught and retried.

## [0.17.0] - 2026-06-24

Forced grid charge with a clean hand-back to Solar/schedule — validated live on
a Pulsar Max.

### Added
- **`button.reboot_gateway`** — reboots the ESP32 gateway itself (the v0.2
  deferred item). Uses the firmware's new auth-only `POST /api/reboot_gateway`
  (no CSRF), so the stateless integration can call it; the CSRF-gated
  `/api/reboot` stays for the gateway's own web UI. Needs gateway firmware with
  the endpoint (v3.2.0-beta.8+).
- **Auto-start grace period** (`autostart_grace_min`, default 0 = off). When set,
  the assistant first sends *"Charging will start in N min — tap Not now / Start
  now"* and only begins after the countdown, so you can override. The countdown
  is cancelled automatically if the car unplugs or the target is reached.
- **"Charging now" follow-up** confirming the charge actually began (after the
  grace period, or immediately when grace is 0).
- **Clean hand-back on finish.** A forced charge (owner-tagged start) overrides
  the charger's Solar-Only / schedule pause for the session. When it reaches
  target the assistant **stops**, then hands control back to the charger's own
  Solar + schedule loops **only if the charger is actually still paused**
  (checks the `gen` flag first). A plain stop normally leaves it armed (`gen=0`),
  so no `resume` is sent — avoiding a blind `resume` that would *restart*
  charging. (We do **not** toggle Eco-Smart off/on — the start already overrides
  it, and toggling risked leaving Solar disabled.)
- **Stop is verified, not trusted (cross-charger hardening).** Some chargers
  (original/Zentri Pulsar, older Plus firmware) can silently drop a Stop. The
  finish now **reads back the charge state, retries the Stop**, and only declares
  "Charged to X%" + hands control back once charging has actually ceased — and
  warns you if the charger keeps ignoring Stop, instead of falsely reporting done.

### Fixed
- **"Paused" charger status was misleading.** Wallbox status 4 ("Paused")
  covers both an active override (Schedule/Solar paused, `gen≠0`) **and** a
  plain stopped/idle session (`gen=0`, e.g. after reaching target). The status
  sensor now shows **"Connected — not charging"** for the idle case and reserves
  **"Paused"** for a real override.
- **Auto-start deadband suppressed the initial charge.** "Plug in at 77%, target
  80%" wouldn't start because a 5% anti-flap margin gated *all* starts. The 5%
  deadband now only applies to **re-starts after reaching target** this session;
  a fresh plug-in starts on any real gap. Reset on unplug.
- **Stop-at-target could miss** when the charging binary sensor lagged 'off'
  after a start/reload — `_is_charging` now also checks the live charge power.
- **Auto-start could stall after an HA restart** when the car was already
  plugged in (no SOC/plug edge to react to) — added a steady tick for autostart
  plus a deferred startup re-check.
- **Notification action buttons were truncating** on the phone — shortened the
  titles ("Start now" / "Snooze 1h" / "Skip").

## [0.16.0] - 2026-06-24

Composable Charge Assistant + native-schedule import.

### Added
- **Composable Charge Assistant**: plug-in **reminders are now a layer** that
  runs on top of any charging strategy; a new **Smart + Solar** strategy
  (solar-first, grid only to finish by departure / inside the window); and an
  **allowed charging window** (e.g. 00:00–06:00) with pre-start, overrun, and a
  cost-warning when a charge runs outside it. Legacy `mode: reminder` configs
  migrate automatically.
- **`import_native_schedules`** service — mirrors the charger's native
  schedules into HA (persisted snapshot) so they're never lost while the
  integration controls charging. Returns the decoded schedules.

### Changed / Fixed
- Options flow: the reminder's **"Tap opens" path** is now a dropdown of your
  Lovelace dashboards + views (still accepts free-text), matching the Add-on.
- Options flow: the **charging window + auto-start grace** no longer appear in
  the **Solar** step — they only gate *grid* charging (Smart charge / Smart +
  Solar), and pure Solar charges from surplus anytime, so they don't apply there.
- `set_config` now allow-lists the option keys it accepts, and the options flow
  **merges** into `entry.options` instead of replacing it (preserves
  `poll_interval` / `tariff`).
- Fixed a `NameError` that crashed solar mode on start.
- **Reminders now say what the *assistant* will do**, not the charger's stale
  native-schedule time. A plug-in reminder under Smart charge + autostart now
  reads "…will charge to 80% as soon as you plug in" (or "…in the 00:00–06:00
  window"), Solar reads "…will charge from spare solar", etc. Reminder-only /
  Off still shows the charger's native next-charge time (correct there, since
  the assistant isn't acting). Previously every reminder appended the native
  next-charge time even when the assistant was going to start immediately —
  promising the wrong thing.

## [0.15.0] - 2026-06-22

### Added
- **Config bridge services** `wallbox_gateway.get_config` and
  `wallbox_gateway.set_config`. `get_config` returns the entry's current
  options (Charge Assistant + tunables) as service response data;
  `set_config` shallow-merges an options object into the entry and reloads
  (restarting the Charge Assistant with the new config). These let the
  companion Add-on host a rich Charge Assistant configuration GUI without the
  native options-flow wizard. Both match the entry by gateway `host` (or the
  only entry if omitted). The options flow remains a fully-functional
  fallback writing the same `entry.options`.
- **Dynamic current control** in Solar mode — the assistant can now command
  the charge current (not just start/stop), modulating it to follow solar
  surplus within configurable min/max amps (supply voltage + phases convert
  power to current). An optional **house-load limit** trims charge current so
  total house draw stays under a cap, read from a user-chosen grid-power
  entity (works without the charger's Power Boost meter) or the charger's own
  meter. New options: `min_current_a`, `max_current_a`, `solar_dynamic`,
  `supply_voltage`, `supply_phases`, `load_limit_w`, `load_power_entity`.
- **Cheapest-window charging** (sub-option of Smart-charge) — charge only during
  the cheapest forecast hours that still reach target by departure. Reads a
  price entity's forecast (Nord Pool `raw_today`/`raw_tomorrow`, Amber
  `forecasts`, Tibber, generic). Safety nets: the departure just-in-time floor
  forces charging if cheap hours run short (car always ready in time), and it
  only ever *stops* a charge it started itself — never a manual one. Falls back
  to plain just-in-time when the price entity has no forecast. New pure,
  unit-tested planner (`price_planner.py`); new options `cheapest_window`,
  `price_entity`.
- **Battery care + cost cap** (smart-charge). A daily target is your everyday
  ceiling; an optional **trip target** raises it only until a deadline
  (`trip_until`) then auto-reverts by time — no one-shot state. A **price cap**
  (`price_cap`) is a hard ceiling that never charges above a price (your
  departure floor still overrides so the car is ready in time). Pure,
  unit-tested guards (`charge_guards.py`); new options `trip_target_pct`,
  `trip_until`, `price_cap`.
- **Charger-control adapter** (`charger_control.py`) — all charge commands now
  go through a `ChargerControl` interface (Wallbox adapter today), so other
  chargers can be added without touching the modes/planner/GUI.
- **Native options flow parity** — the dynamic-current, cheapest-window and
  battery-care/price-cap settings are now in the native options flow too, so
  Container/Core users (no Add-on) can configure them.
- **Surplus source** for solar mode — works without a ready-made "surplus"
  sensor: derive it from a **grid-power** sensor (export = surplus; configurable
  sign) or from **solar production − house load**. New options `surplus_source`,
  `grid_entity`, `grid_export_negative`, `solar_entity`, `load_entity` (pure,
  unit-tested derivation in `charge_guards.py`).
- **Charging cost sensors** — `Charging cost (7 days)` and `(this month)`,
  computed natively from the firmware charge-log + your tariff (each burst
  billed at the rate of the hours it ran in; solar is free). Real HA entities
  with long-term statistics. The tariff is mirrored from the Add-on into the
  config entry (`entry.options['tariff']`) via the existing config bridge —
  set it once in the Add-on's tariff editor. New pure cost engine
  (`cost_engine.py`), a Python port of the Add-on's `cost.js` proven equivalent
  by shared-scenario tests.
- **Unit-test suite** (`tests/`, 48 cases) — pure-logic tests for the planner,
  charger adapter, and guards, plus controller-decision (glue) tests with a
  fake hass (effective target, price-cap gating, trip target, surplus
  derivation). Run with `py tests/run_all.py`.

## [0.14.4] - 2026-06-22

### Fixed
- **Grid power L1/L2/L3** are now enabled by default (diagnostic category),
  matching the MQTT discovery entities — they were created but disabled, so
  they showed in MQTT but not in the integration. Reported by a Pulsar Max +
  EM340 user.

## [0.14.3] - 2026-06-22

### Added
- Per-phase grid power **Grid power L1 / L2 / L3** sensors (from the EM340 /
  3-phase Power Boost `r_dca` reading). Diagnostic, off by default — enable on
  a 3-phase install. The summed **House power** + **Lifetime energy** sensors
  were already present.

## [0.14.2] - 2026-06-21

### Fixed
- Original/Zentri Pulsar (#12): the **Charger status**, **Charging**, and
  **Car connected** entities now read `r_dat.st` when the charger doesn't serve
  `r_sta` (so they work on the original Pulsar, not just Plus/MAX), via a new
  charger-family-aware status helper. Status labels use a Zentri-specific map
  (st4 = charge ramp, no longer shown as "Paused"). Charging power already
  flowed through the firmware's derived `cp` — needs gateway firmware
  **v3.2.0-beta.2+**.

## [0.3.1] - 2026-06-12

### Added

- **Live-session energy sensors**, backed by the charger's `r_lse`
  feed (polled alongside the other BAPI reads, same best-effort
  fallback):
  - `sensor.green_energy_session` — solar kWh for the current session
  - `sensor.grid_energy_session` — grid kWh for the current session
  - `sensor.surplus_power` — live solar surplus (kW)
  - `sensor.active_feature` — which feature is controlling (diagnostic,
    disabled by default)
  - `sensor.control_mode` — canonical control-mode code (diagnostic,
    disabled by default)

### Security

- `r_lse` includes a `user_id` field (the Wallbox account id). It is
  parsed out and **never** exposed as an entity, attribute, or log
  line — `_parse_lse` reads only the public energy/feature fields.

## [0.3.0] - 2026-06-10

### Added

- **Full parity with the firmware's MQTT discovery** — ~30 additional
  sensors and binary_sensors so the native integration surfaces the
  same data an MQTT user already gets (charger firmware/project,
  session counters, power-boost limit, network info, OCPP status,
  notifications, power-sharing, phase-switch, timezone, boot/health
  diagnostics). Diagnostic entities are disabled by default via
  `entity_category`.
- **Controls:** auto-lock timeout (number, minutes), Eco-Smart solar
  target (number, %), reboot-charger button.

## [0.2.0] - 2026-06-08

The control-surface release. v0.1 was sensors-only and didn't let HA
automations actually do anything; v0.2 adds the entities that map
directly onto what the gateway already exposes — `start`/`stop`/`lock`/
`unlock`/`current` actions plus the `s_alo` and `s_ecos` BAPI methods.

### Added

- **`switch.charging`** — start / stop charging via
  `/api/command?action=start|stop`.
- **`switch.lock`** — lock / unlock via `action=lock|unlock`. Reads
  state from the realtime charger status (code 6 = Locked).
- **`switch.auto_lock_enabled`** — toggles auto-lock-after-disconnect
  via the `s_alo` BAPI bare-integer shape. Restores the previously-set
  window when re-enabling; defaults to 60 s on first turn-on. Read
  state is parsed from `g_alo`, which the coordinator pulls each tick.
- **`number.max_current`** — 6 – 32 A slider that hits
  `action=current&value=N`. Reads from the realtime `cm` field with
  status `ic` as a fallback.
- **`select.eco_smart_mode`** — Disabled / Full Green / Eco Smart
  options via `s_ecos`. Preserves the existing `esp` (solar power
  target %) across mode changes so toggling Disabled ↔ Eco doesn't
  reset the user's solar target.
- **`button.refresh_now`** — forces a coordinator refresh without
  waiting for the next poll tick. Useful after writing settings via
  the dashboard or curl when HA state hasn't caught up yet.
- Coordinator now pulls `g_alo`, `g_ecos`, and `r_dca` each tick
  (best-effort, via `return_exceptions=True` so a transient BLE
  blip doesn't flap the device offline). Prior parsed values
  carry forward when a BAPI read fails.
- **`binary_sensor.schedule_paused`** — surfaces the Wallbox app's
  "Schedule & Solar charging paused" state. Backed by
  `r_dat.gen != 0`, the sticky manual-override flag: ON when the
  schedule has been overridden (Stop in our gateway, or Pause in
  the app), OFF when armed. Independent of whether the charger is
  currently charging — a manual Start while the schedule is paused
  will keep this sensor ON, matching the official app's behavior.
- **`button.resume_schedule`** — fires the gateway's
  `/api/command?action=resume`, which maps to `s_cmode` with
  `{"mode":0}`. Clears the override flag so the schedule + Eco
  Smart loops resume controlling the charger. HA automations
  paired with `binary_sensor.schedule_paused` can implement
  "auto-resume after N minutes of manual override" patterns.

### Fixed

- `sensor.<name>_mains_voltage` + `sensor.<name>_house_power` were
  reading from `chg_volt` / `chg_house_power` keys in `/api/status`
  which the gateway doesn't populate. Both values actually live
  behind the BAPI `r_dca` (power-meter) call. Coordinator now
  polls `r_dca` alongside the existing endpoints, parses
  `{v1, p1, p2, p3}` into a `meter` dict, and both sensors read
  voltage_v + house_power_w from there. Same path the gateway's
  own dashboard uses. House power is summed across all three
  phases (negative = exporting to grid, positive = importing).

### Deferred to v0.3

- **`button.reboot_gateway`** — `POST /api/reboot` requires a CSRF
  token paired with the browser session, which the integration can't
  obtain without a firmware-side auth-only endpoint. 3.0's frozen
  firmware branch can't add that without re-opening the freeze, so
  this lands in v0.3 after the next firmware cycle exposes an
  integration-friendly reboot path.
- Granular `number.auto_lock_minutes` for the auto-lock window
  (currently fixed at the prior seconds value or 60 s default).
- Granular `number.eco_smart_power_pct` for the solar power target
  (currently preserved but not exposed for editing).

### Compatibility

- Home Assistant **2024.12** or newer.
- Gateway firmware **v3.0.0** or newer.

## [0.1.0] - 2026-06-07

First release. Read-only sensor surface — install the integration
to see the charger as a native HA device without needing an MQTT
broker.

### Added

- Config flow wizard (single-step probe; charger serial number used
  as the stable unique id).
- `DataUpdateCoordinator` polling four endpoints in parallel each
  tick (`/api/status`, `/api/charger`, `/api/diag/disconnects`,
  `/api/health`) with a 10 s default interval.
- Six sensor entities: `charger_status` (enum), `charging_power`
  (kW), `session_energy` (kWh), `house_power` (W), `mains_voltage`
  (V), `ble_rssi` (dBm, disabled by default).
- Two binary sensors: `ble_connected`, `charging`.
- Single device per gateway with manufacturer/model/firmware fields
  populated from the gateway status response.
- English translations.
