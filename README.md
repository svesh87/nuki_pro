<p align="center">
  <img src="https://raw.githubusercontent.com/msdevio/nuki_pro/main/docs/nuki_logo_readme.png" alt="Nuki" width="220">
</p>

# Nuki Pro — Home Assistant integration for the Nuki Smart Lock (5th generation)

> Unofficial community integration, not affiliated with Nuki Home Solutions. The Nuki name and logo are trademarks of Nuki Home Solutions GmbH; they are only used to identify the supported devices and are not covered by the MIT license.

[Version française](README.fr.md) (upstream text, without the changes of this fork)

> **Fork [svesh87/nuki_pro](https://github.com/svesh87/nuki_pro)** of [msdevio/nuki_pro](https://github.com/msdevio/nuki_pro), versions `0.1.0-sv.N`. Same domain `nuki_pro`. What it adds:
>
> - **No token needed**: leave the token empty and the lock runs on its local MQTT API only (no Nuki account, no cloud).
> - **Matter as the action channel**: lock, unlock and open go through the lock entity of the same lock added to Matter, so "Allow locking" can stay off in the Nuki app. The state still comes from MQTT.
> - **Who and how**: a people list `authId = person, via` per lock (e.g. `178887 = Alice, fob`) names the person and the way (fob, app, web…) of every MQTT lock action, without the cloud; events and "Last …" sensors get `via` and `trusted`.
> - **The logbook says who**: a person of the list may be an HA person (`178887 = person.alice, fob`, or her name). Her name is shown, and the lock's state changes are written in her HA user's context, so the logbook (Activity) shows her. An unlock pressed in HA keeps the presser's context until the lock reports the new state; a manual turn right after is nobody's.
> - **Linked locks**: two locks on one door; a trusted opening of one (a person of the list or the lock button, never by hand nor by a Matter/MQTT command) unlocks the other, in the same person's context.
> - The **Locked** binary sensor is off by default: it repeats the lock entity.
> - **Button and fob presses** entity (`button_press_1..3`, `fob_press_1..3`), a **Problem** binary sensor (jam, calibration, batteries, MQTT down) and a `command_failed` activity event.
> - Fixes for MQTT only setups: `keypadMountingState` is read from MQTT, and a lock without keypad no longer gets keypad entities.
> - Russian translation.

Custom integration for the **Nuki Smart Lock Pro (5th generation)**, and more broadly the Nuki type 5 locks (Go, Pro, Ultra) and the 3.0/4.0 Pro.
It gives access to every feature of the lock **without a Bridge** (not compatible with the 5th generation) and **without a Thread border router**:

- **Nuki Web API** (token, optional in this fork): state, settings, users, keypad codes, activity log with names;
- **Local MQTT** (optional with a token, required without): instant state and actions on your network, with automatic fallback to the Web API;
- **Matter** (optional, actions only): lock actions through the Matter lock entity of the same lock.

## Entities

| Type | Entities |
| --- | --- |
| Lock | Lock, unlock, open (unlatch); open, opening and jammed states; `changed_by` = last person |
| Sensors | Battery (%), Lock state, Mode, Door security, **Last user**, **Last unlock user**, **Last unlatch user**, **Last lock user**, Last action, Last action trigger, Last action time, Firmware, Nuki server state |
| Binary sensors | Locked (off by default: it repeats the lock entity), Battery critical, Charging, Night mode active, MQTT connection, Nuki server connection, Web API connection, **Problem** (attribute `problems`: `motor_blocked`, `uncalibrated`, `battery_critical`, `keypad_battery_critical`, `door_sensor_battery_critical`, `mqtt_offline`, `web_api_offline`) |
| Switches | Auto lock, Button enabled, LED enabled, Automatic updates, Slow speed in night mode, Pairing via button, Detached cylinder, Lift-up handle, Automatic battery type detection, **Access "name"** (one per app user) |
| Selects | Single button press, Double button press, Motor speed, Lock 'n' Go timeout, Unlatch duration, Bluetooth advertising mode, Battery type |
| Number | Auto lock timeout |
| Buttons | Lock 'n' Go, Lock 'n' Go with unlatch (disabled by default), Full lock, Refresh |
| Event | **Activity**: every lock action with the person, the way (`via`), `trusted`, the trigger and the source (code, fingerprint), button or fob presses set to "no action", rejected codes and fingerprints, commands refused by the lock; **Button and fob presses** (MQTT only): `button_press_1..3`, `fob_press_1..3` |

### Accessories

Each paired accessory becomes its own device, linked to the lock ("connected via"):

| Device | Entities |
| --- | --- |
| **Door sensor** | Door open/closed, State (closed, open, calibrating, removed…), Battery critical, Tamper, **Events**: door opened, door closed, door left open, status mismatch, sensor jammed |
| **Keypad** (Keypad / Keypad 2) | Battery critical, Tamper and Mounting (Keypad 2 anti-theft), one **Access** switch per keypad code (number of fingerprints as an attribute) |
| **Fob** | Single, double and triple press actions, fob **Access** switch |

"Door security" (closed and locked, closed not locked, open) stays on the lock because it combines both. An accessory only shows up once paired; when added later, its entities are created without a restart.

Rarely used settings are created disabled: enable them from the device page.

The attributes of the "Last …" sensors give the action, the trigger, the source and the timestamp. Keypad codes are never exposed.

## Requirements

1. **Nuki Web API token** (optional): on [web.nuki.io](https://web.nuki.io), menu **API**, generate a token with the permissions to view and manage smart locks, operate them, manage authorizations and configuration, and view the activity log. Nuki Web must be enabled for the lock in the Nuki app. Without a token, settings, users, keypad codes and the cloud log are not available.
2. **MQTT** (optional with a token, required without): in the Nuki app, lock settings, *Features & Configuration* > *Smart Home* > *MQTT*:
   - broker address (Mosquitto), username and password (32 characters at most); Nuki requires port 1883 without TLS, on the local network;
   - **turn off "Auto discovery"**, otherwise the lock creates duplicate entities in the MQTT integration;
   - keep **"Allow locking"** on for local actions over MQTT; with the Matter channel it can stay off.
3. **Matter** (optional): the same lock added to the Matter integration; its lock entity is chosen in the options. You may hide that entity: the Nuki Pro lock entity is the one to use.

## Installation

### With HACS (recommended)

Nuki Pro is in the default HACS store:

[![Open your Home Assistant instance and open the Nuki Pro repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=msdevio&repository=nuki_pro&category=integration)

1. In HACS, search for **Nuki Pro**, open it and select **Download**.
2. Restart Home Assistant.

HACS then reports new versions (GitHub releases).

If Nuki Pro does not show up in the search yet, add it as a custom repository: HACS > ⋮ menu > **Custom repositories**, URL `https://github.com/msdevio/nuki_pro`, type **Integration**.

### Manually

Copy the `custom_components/nuki_pro` folder into the `custom_components` folder of your Home Assistant configuration (Samba, SSH or Studio Code Server add-on), to get `/config/custom_components/nuki_pro/`. Restart Home Assistant.

### Adding the lock

**Settings > Devices & services > Add integration > Nuki Pro**, paste the token, then choose whether to use MQTT. Leave the token empty for MQTT only: the locks announced on the broker are listed, the type and name come from the lock. When the lock's MQTT is on, Home Assistant also offers the lock under "Discovered".

If you used another Nuki integration before, remove it and revoke its token on web.nuki.io.

### Options

| Option | Default | Effect |
| --- | --- | --- |
| Web API polling interval | Empty = automatic: 30 s, or 300 s while MQTT is online | 15 to 3600 s (Nuki limit: 1000 requests per hour). With a token only |
| Channel for lock actions | Automatic | MQTT when online, else Web API; or force MQTT, Web API or **Matter**. With Matter, Lock 'n' Go and full lock (no Matter command) take the automatic path |
| Matter lock entity | — | The lock entity of the same lock in the Matter integration; required for the Matter channel |
| People | — | One `authId = person, via` per line, e.g. `178887 = Alice, fob`, `66368 = -, web` (`-` = nobody). The ids come in each `lockActionEvent` and differ from lock to lock. Wins over the cloud names. Only these ids (and the lock button) are `trusted` |
| Also unlock on a trusted opening | — | Other Nuki Pro locks (two locks on one door). A live MQTT unlock or unlatch by a person of the list or the lock button unlocks them through their own channel, if they are locked. Never by hand, nor by a Matter or MQTT command. Their own openings in the next 10 s are not passed on (no ping-pong) |
| One switch per user or code | Yes | Turn it off if you have many codes. With a token only |

## Languages

The interface is available in **English**, **French**, **German**, **Spanish**, **Dutch**, **Italian** and **Russian**. Forms, states, actions and error messages follow each user's language; entity and device names are created in the system language when the integration is added. Other languages fall back to English. New translations are welcome in `custom_components/nuki_pro/translations/` (`tests/test_translations.py` checks that every file has the same keys and placeholders as `en.json`).

## Actions (services)

All of them target the lock entity.

```yaml
# Full lock (double turn)
action: nuki_pro.lock_action
target:
  entity_id: lock.front_door
data:
  action: full_lock          # unlock, lock, unlatch, lock_n_go, lock_n_go_unlatch, full_lock
  transport: web             # optional: auto, mqtt, web, matter

# Keypad code valid on Mondays and Fridays from 9:00 to 12:30
action: nuki_pro.create_keypad_code
target:
  entity_id: lock.front_door
data:
  name: Delivery
  code: "456789"             # 6 digits from 1 to 9, not starting with 12
  allowed_weekdays: [mon, fri]
  allowed_from_time: "09:00"
  allowed_until_time: "12:30"

# Disable an access (name or id)
action: nuki_pro.update_authorization
target:
  entity_id: lock.front_door
data:
  authorization: Delivery
  enabled: false

# Delete an access
action: nuki_pro.delete_authorization
target:
  entity_id: lock.front_door
data:
  authorization: Delivery
```

`nuki_pro.get_authorizations` and `nuki_pro.get_logs` (`limit` from 1 to 50) return a response usable in scripts (`response_variable`).

## Automations

The **Activity** entity fires on every action. Example: a notification when someone opens the door with a keypad code.

```yaml
triggers:
  - trigger: state
    entity_id: event.front_door_activity
conditions:
  - condition: template
    value_template: >
      {{ trigger.to_state.attributes.event_type in ['unlock', 'unlatch']
         and trigger.to_state.attributes.source == 'keypad_code' }}
actions:
  - action: notify.notify
    data:
      message: "Door opened by {{ trigger.to_state.attributes.user }}"
```

Event types of the **Activity** entity: `unlock`, `lock`, `unlatch`, `lock_n_go`, `lock_n_go_unlatch`, `full_lock`, `button_no_action`, `fob_no_action`, `wrong_code`, `wrong_fingerprint`, `command_failed` (attributes `error_code`, e.g. `0x45`, and the reason in `completion`).

Attributes of an MQTT activity: `user` (the person), `via` (the way from the people list for app, fob and web actions; else the trigger: `button`, `manual`, `homekit_matter`, `mqtt`, `auto_lock`, `keypad`…), `trusted` (the lock button, or an id of the people list), `auth_id`, `trigger`, `presses`.

Event types of the **Button and fob presses** entity: `button_press_1`, `button_press_2`, `button_press_3`, `fob_press_1`, `fob_press_2`, `fob_press_3`.

Event types of the door sensor **Events** entity: `door_opened`, `door_closed`, `door_ajar_warning` (door left open), `door_status_mismatch`, `door_sensor_jammed`.

Tip: in the Nuki app, set a button (or fob) action to "no action". With MQTT, each press then fires `button_no_action` (or `fob_no_action`) with a `presses` attribute, and `button_press_N` (or `fob_press_N`) on the presses entity, usable as an automation button.

Entity ids depend on the lock name and on the Home Assistant language: check them on the device page.

## How it works

- With MQTT, the state arrives instantly and its values win; the Web API is polled every 5 minutes for settings, users and the log, and right after each activity to get the person's name.
- Without MQTT, the Web API is polled every 30 s: state, settings and log (2 requests per cycle, about 250 per hour for a limit of 1000); users are read again every 15 minutes and after each change.
- When MQTT goes down (lock offline, broker stopped), the Web API takes over at 30 s, without making the entities unavailable. An MQTT action without an answer is resent through the Web API; it cannot run late (10 s expiry on MQTT 5, QoS 0 on MQTT 3.1.1).
- If the token is revoked while MQTT works, the lock stays usable locally and Home Assistant asks for a new token.
- Without a token (this fork), nothing is polled: the state, events and actions are MQTT only (or Matter for the actions). The lock is found from its retained `nuki/<NUKI_ID>/deviceType` topic.
- With the Matter channel, the integration calls `lock.lock`, `lock.unlock` and `lock.open` on the chosen Matter entity; Nuki reports such actions on MQTT with trigger 171 (`homekit_matter`), never trusted for linked locks.
- Setting changes show up at once, then are confirmed by the next read.
- Users changed in the Nuki app reach Nuki Web only once a day: the **Refresh** button requests a sync.

## Troubleshooting

- **Diagnostics**: device page > ⋮ > *Download diagnostics* (token, codes, names and GPS position are redacted).
- **Debug logs**:

  ```yaml
  logger:
    logs:
      custom_components.nuki_pro: debug
  ```

- **"Nothing received on this topic"**: check MQTT in the Nuki app and the `nuki/<NUKI_ID>` topic with MQTT Explorer, or untick MQTT.
- **MQTT connection flapping**: known issue of firmware 5.9.4 over Wi-Fi; the integration falls back to the Web API meanwhile.

## Development

```bash
uv venv -p 3.14 .venv
uv pip install --python .venv/bin/python -r requirements_test.txt
.venv/bin/python -m pytest tests/
```

80 tests cover the Web API only mode, the MQTT mode, the MQTT only mode (no token), the Matter channel, the people list and its HA persons, the linked locks, the accessories, the config flow, the diagnostics, the brand images and the translations (Home Assistant 2026.10.4). They also run in GitHub Actions, with the hassfest and HACS validations.

Sources: [Web API specification](https://api.nuki.io/static/swagger/swagger.json), [MQTT API specification v1.6](https://developer.nuki.io/t/about-the-mqtt-category/14233), [Nuki documentation](https://docs.nuki.io/guide/).

## License

Code under the [MIT](LICENSE) license © 2026 msdevio. The Nuki logo (`brand/` folder) remains the property of Nuki Home Solutions GmbH.
