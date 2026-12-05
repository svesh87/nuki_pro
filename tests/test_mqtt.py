"""Web API + local MQTT mode."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    async_fire_mqtt_message,
    async_mock_service,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.nuki_pro.const import ActionTransport, LockAction

from .conftest import MQTT_TOPIC, NUKI_ID, make_entry, mock_web_api

# HA's MQTT client keeps a periodic housekeeping timer alive between tests
pytestmark = pytest.mark.parametrize("expected_lingering_timers", [True])

LOCK = "lock.porte_d_entree"
EVENT = "event.porte_d_entree_activity"

RETAINED = {
    "deviceType": "5",
    "name": "Porte d'entrée",
    "firmware": "5.10.2",
    "connected": "true",
    "serverConnected": "true",
    "mode": "2",
    "state": "1",
    "batteryCritical": "false",
    "batteryChargeState": "92",
    "batteryCharging": "true",
    "keypadBatteryCritical": "false",
    "doorsensorState": "2",
    "doorsensorBatteryCritical": "false",
}


@pytest.fixture
async def setup_mqtt(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    aioclient_mock: AiohttpClientMocker,
) -> MqttMockHAClient:
    """Set up the entry, then deliver the retained topics."""
    mock_web_api(aioclient_mock)
    entry = make_entry(use_mqtt=True)
    entry.add_to_hass(hass)
    with patch("custom_components.nuki_pro.coordinator.MQTT_INITIAL_WAIT", 0.01):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    for topic, payload in RETAINED.items():
        async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/{topic}", payload, retain=True)
    await asyncio.sleep(0.3)
    await hass.async_block_till_done()
    return mqtt_mock


async def _push(hass: HomeAssistant, topic: str, payload: str) -> None:
    async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/{topic}", payload)
    await asyncio.sleep(0.3)
    await hass.async_block_till_done()


async def test_push_state(hass: HomeAssistant, setup_mqtt: MqttMockHAClient) -> None:
    """MQTT values win over the Web API ones and arrive instantly."""
    assert hass.states.get("binary_sensor.porte_d_entree_mqtt_connection").state == "on"
    assert hass.states.get("sensor.porte_d_entree_battery").state == "92"
    assert hass.states.get("binary_sensor.porte_d_entree_charging").state == "on"
    assert hass.states.get("sensor.porte_d_entree_firmware").state == "5.10.2"

    await _push(hass, "state", "7")
    assert hass.states.get(LOCK).state == "opening"
    await _push(hass, "state", "5")
    assert hass.states.get(LOCK).state == "open"
    await _push(hass, "doorsensorState", "3")
    assert hass.states.get("binary_sensor.porte_d_entree_door_sensor").state == "on"
    door_event = hass.states.get("event.porte_d_entree_door_sensor_events")
    assert door_event.attributes["event_type"] == "door_opened"
    assert hass.states.get("sensor.porte_d_entree_door_security").state == "open"
    await _push(hass, "state", "254")
    assert hass.states.get(LOCK).state == "jammed"


async def test_activity_event(hass: HomeAssistant, setup_mqtt: MqttMockHAClient) -> None:
    """lockActionEvent fires the event entity with the person's name."""
    # Unlatch with keypad code 21 (Femme de ménage), source 1 = code
    await _push(hass, "lockActionEvent", "3,0,99,21,1")
    event = hass.states.get(EVENT)
    assert event.attributes["event_type"] == "unlatch"
    assert event.attributes["user"] == "Femme de ménage"
    assert event.attributes["trigger"] == "keypad"
    assert event.attributes["source"] == "keypad_code"
    assert (
        hass.states.get("sensor.porte_d_entree_last_unlatch_user").state
        == "Femme de ménage"
    )

    # Lock from the app by Alice (auth 11)
    await _push(hass, "lockActionEvent", "2,0,11,0,0")
    assert hass.states.get(EVENT).attributes["user"] == "Alice"
    assert hass.states.get("sensor.porte_d_entree_last_lock_user").state == "Alice"
    assert hass.states.get("sensor.porte_d_entree_last_action").state == "lock"

    # Button pressed twice while set to "no action": automation trigger only
    await _push(hass, "lockActionEvent", "90,2,0,0,2")
    event = hass.states.get(EVENT)
    assert event.attributes["event_type"] == "button_no_action"
    assert event.attributes["presses"] == 2
    assert hass.states.get("sensor.porte_d_entree_last_action").state == "lock"


async def test_retained_event_ignored(
    hass: HomeAssistant, setup_mqtt: MqttMockHAClient
) -> None:
    """A retained lockActionEvent replayed on subscribe is not a new event."""
    before = hass.states.get(EVENT).state
    async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/lockActionEvent", "1,0,11,0,0", retain=True)
    await asyncio.sleep(0.3)
    await hass.async_block_till_done()
    assert hass.states.get(EVENT).state == before


async def test_lock_over_mqtt(
    hass: HomeAssistant,
    setup_mqtt: MqttMockHAClient,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Actions are published on lockAction (QoS 2) and wait for commandResponse."""
    task = hass.async_create_task(
        hass.services.async_call("lock", "lock", {"entity_id": LOCK}, blocking=True)
    )
    await asyncio.sleep(0.1)
    call = setup_mqtt.async_publish.call_args
    assert call.args == (f"{MQTT_TOPIC}/lockAction", "2", 2, False)
    assert call.kwargs == {"message_expiry_interval": 10}
    async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/commandResponse", "0")
    await task
    assert not [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/action")]


async def test_mqtt_command_rejected(
    hass: HomeAssistant, setup_mqtt: MqttMockHAClient
) -> None:
    """A non-zero commandResponse is reported with its meaning."""
    task = hass.async_create_task(
        hass.services.async_call("lock", "unlock", {"entity_id": LOCK}, blocking=True)
    )
    await asyncio.sleep(0.1)
    async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/commandResponse", "69")
    with pytest.raises(HomeAssistantError, match="busy"):
        await task
    await hass.async_block_till_done()
    event = hass.states.get(EVENT).attributes
    assert event["event_type"] == "command_failed"
    assert (event["error_code"], event["completion"]) == ("0x45", "busy")


async def test_fallback_to_web(
    hass: HomeAssistant,
    setup_mqtt: MqttMockHAClient,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """No MQTT answer (Allow locking off?): the Web API takes over."""
    with patch("custom_components.nuki_pro.coordinator.MQTT_COMMAND_TIMEOUT", 0.2):
        await hass.services.async_call("lock", "unlock", {"entity_id": LOCK}, blocking=True)
    calls = [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/action")]
    assert calls[-1][2] == {"action": 1}


async def test_mqtt_offline_uses_web(
    hass: HomeAssistant,
    setup_mqtt: MqttMockHAClient,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """When the lock reports connected=false, Web API values are used."""
    await _push(hass, "connected", "false")
    assert hass.states.get("binary_sensor.porte_d_entree_mqtt_connection").state == "off"
    # Web API battery (87) replaces the frozen MQTT one (92)
    assert hass.states.get("sensor.porte_d_entree_battery").state == "87"
    assert hass.states.get(LOCK).state == "locked"
    await hass.services.async_call("lock", "unlock", {"entity_id": LOCK}, blocking=True)
    calls = [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/action")]
    assert calls[-1][2] == {"action": 1}


async def test_unknown_event_action_ignored(
    hass: HomeAssistant, setup_mqtt: MqttMockHAClient
) -> None:
    """An unexpected action code neither crashes nor changes the last action."""
    await _push(hass, "lockActionEvent", "2,0,11,0,0")
    await _push(hass, "lockActionEvent", "240,0,0,0,0")
    assert hass.states.get("sensor.porte_d_entree_last_action").state == "lock"


async def test_revoked_token_keeps_mqtt_control(
    hass: HomeAssistant,
    setup_mqtt: MqttMockHAClient,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A rejected token asks for a new one but the lock stays usable over MQTT."""
    from .conftest import API, SMARTLOCK_ID

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/smartlock/{SMARTLOCK_ID}", status=401)
    coordinator = hass.config_entries.async_entries("nuki_pro")[0].runtime_data
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]
    assert hass.states.get(LOCK).state == "locked"
    assert hass.states.get("binary_sensor.porte_d_entree_web_api_connection").state == "off"

    task = hass.async_create_task(
        hass.services.async_call("lock", "unlock", {"entity_id": LOCK}, blocking=True)
    )
    await asyncio.sleep(0.1)
    async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/commandResponse", "0")
    await task
    assert setup_mqtt.async_publish.call_args.args[:2] == (f"{MQTT_TOPIC}/lockAction", "1")


async def test_retained_command_response_ignored(
    hass: HomeAssistant, setup_mqtt: MqttMockHAClient
) -> None:
    """A retained commandResponse replayed by the broker is not an answer."""
    with patch("custom_components.nuki_pro.coordinator.MQTT_COMMAND_TIMEOUT", 0.3):
        task = hass.async_create_task(
            hass.services.async_call(
                "nuki_pro",
                "lock_action",
                {"entity_id": LOCK, "action": "lock", "transport": "mqtt"},
                blocking=True,
            )
        )
        await asyncio.sleep(0.1)
        async_fire_mqtt_message(
            hass, f"{MQTT_TOPIC}/commandResponse", "0", retain=True
        )
        with pytest.raises(HomeAssistantError):
            await task


async def _setup_mqtt_only(hass: HomeAssistant, options: dict | None = None):
    """MQTT-only entry (no token) with the retained topics delivered."""
    entry = make_entry(use_mqtt=True, token=None)
    entry.add_to_hass(hass)
    if options:
        hass.config_entries.async_update_entry(entry, options=options)
    with patch("custom_components.nuki_pro.coordinator.MQTT_INITIAL_WAIT", 0.01):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    for topic, payload in RETAINED.items():
        async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/{topic}", payload, retain=True)
    await asyncio.sleep(0.3)
    await hass.async_block_till_done()
    return entry


async def test_mqtt_only_entry(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """No token: state and actions over MQTT, never a Web API call."""
    entry = await _setup_mqtt_only(hass)
    assert entry.runtime_data.web is None
    assert entry.runtime_data.update_interval is None
    assert hass.states.get(LOCK).state == "locked"
    assert hass.states.get("sensor.porte_d_entree_battery").state == "92"

    task = hass.async_create_task(
        hass.services.async_call("lock", "unlock", {"entity_id": LOCK}, blocking=True)
    )
    await asyncio.sleep(0.1)
    async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/commandResponse", "0")
    await task
    assert mqtt_mock.async_publish.call_args.args[:2] == (f"{MQTT_TOPIC}/lockAction", "1")
    assert aioclient_mock.call_count == 0


async def test_flow_mqtt_helpers(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> None:
    """The config flow reads the retained topics of the locks on the broker."""
    from custom_components.nuki_pro import config_flow

    with patch.object(config_flow, "MQTT_SCAN_SECONDS", 0.3):
        scan = hass.async_create_task(config_flow._async_scan_mqtt_locks(hass))
        await asyncio.sleep(0.1)
        async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/deviceType", "5", retain=True)
        async_fire_mqtt_message(hass, "nuki/0BADCAFE/deviceType", "2", retain=True)
        async_fire_mqtt_message(hass, "nuki/bridge/deviceType", "4", retain=True)
        assert await scan == {NUKI_ID: MQTT_TOPIC}

    read = hass.async_create_task(config_flow._async_read_lock_info(hass, MQTT_TOPIC))
    await asyncio.sleep(0.1)
    async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/deviceType", "5", retain=True)
    async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/name", "Нижний", retain=True)
    assert await read == (5, "Нижний")


MATTER_LOCK = "lock.porte_d_entree_matter"


async def test_matter_channel(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Matter channel: lock, unlock and open go to the Matter entity."""
    entry = await _setup_mqtt_only(
        hass, {"action_transport": "matter", "matter_lock": MATTER_LOCK}
    )
    coordinator = entry.runtime_data
    calls = {
        service: async_mock_service(hass, "lock", service)
        for service in ("lock", "unlock", "open")
    }
    await coordinator.async_lock_action(LockAction.UNLOCK)
    await coordinator.async_lock_action(LockAction.UNLATCH)
    await coordinator.async_lock_action(LockAction.LOCK)
    for service in ("lock", "unlock", "open"):
        assert [call.data for call in calls[service]] == [{"entity_id": MATTER_LOCK}]
    mqtt_mock.async_publish.assert_not_called()

    # Through the integration's own service, the channel can be forced
    await hass.services.async_call(
        "nuki_pro",
        "lock_action",
        {"entity_id": LOCK, "action": "unlock", "transport": "matter"},
        blocking=True,
    )
    assert len(calls["unlock"]) == 2

    # No Matter command for Lock 'n' Go: the automatic path (MQTT) takes over
    task = hass.async_create_task(coordinator.async_lock_action(LockAction.LOCK_N_GO))
    await asyncio.sleep(0.1)
    assert mqtt_mock.async_publish.call_args.args[:2] == (f"{MQTT_TOPIC}/lockAction", "4")
    async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/commandResponse", "0")
    await task

    # ... unless Matter was asked for explicitly
    with pytest.raises(ServiceValidationError):
        await coordinator.async_lock_action(LockAction.LOCK_N_GO, ActionTransport.MATTER)

    coordinator.matter_lock = None
    with pytest.raises(ServiceValidationError):
        await coordinator.async_lock_action(LockAction.UNLOCK)
    assert aioclient_mock.call_count == 0


# The people list of a real lock (upper door, 05.12.2026)
PEOPLE = """
# fobs
178887 = Серёжа, фоб
239433 = Света, фоб
61042 = Серёжа, приложение
314733 = Света, приложение
66368 = —, сайт
"""


@pytest.mark.parametrize(
    ("payload", "user", "via", "trusted"),
    [
        ("3,0,178887,0,0", "Серёжа", "фоб", True),
        ("2,0,239433,0,0", "Света", "фоб", True),
        ("1,0,61042,0,0", "Серёжа", "приложение", True),
        ("2,0,314733,0,0", "Света", "приложение", True),
        ("1,0,66368,0,0", None, "сайт", True),
        ("1,2,0,0,1", None, "button", True),
        ("1,1,0,0,0", None, "manual", False),
        ("1,0,52929,0,0", None, "system", False),  # the other lock's id
        ("1,171,0,0,0", None, "homekit_matter", False),
        ("1,172,0,0,0", None, "mqtt", False),
        ("2,6,0,0,0", None, "auto_lock", False),
    ],
)
async def test_who_opened(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    payload: str,
    user: str | None,
    via: str,
    trusted: bool,
) -> None:
    """Each lockActionEvent seen on the real lock gets its person and way."""
    await _setup_mqtt_only(hass, {"action_transport": "auto", "auth_labels": PEOPLE})
    await _push(hass, "lockActionEvent", payload)
    attributes = hass.states.get(EVENT).attributes
    assert (attributes["user"], attributes["via"], attributes["trusted"]) == (
        user,
        via,
        trusted,
    )
    last = hass.states.get("sensor.porte_d_entree_last_user")
    assert last.attributes["via"] == via
    assert last.attributes["trusted"] is trusted


async def test_ha_person_context(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """A person of the list that is an HA person: its name, and its HA user as
    the context of the lock's state change (the logbook shows who it was)."""
    hass.states.async_set(
        "person.sergei", "home", {"friendly_name": "Sergei", "user_id": "u-sergei"}
    )
    hass.states.async_set(
        "person.svetlana", "home", {"friendly_name": "Svetlana", "user_id": "u-sveta"}
    )
    people = (
        "178887 = person.sergei, брелок\n"
        "239433 = svetlana, брелок\n"
        "61042 = person.nobody, приложение\n"
    )
    await _setup_mqtt_only(hass, {"action_transport": "auto", "auth_labels": people})

    await _push(hass, "lockActionEvent", "1,0,178887,0,0")
    event = hass.states.get(EVENT)
    assert event.attributes["user"] == "Sergei"
    assert event.context.user_id == "u-sergei"
    await _push(hass, "state", "3")
    lock = hass.states.get(LOCK)
    assert (lock.state, lock.context.user_id) == ("unlocked", "u-sergei")
    assert lock.attributes["changed_by"] == "Sergei"

    # By name, case aside
    await _push(hass, "lockActionEvent", "2,0,239433,0,0")
    await _push(hass, "state", "1")
    lock = hass.states.get(LOCK)
    assert (lock.state, lock.context.user_id) == ("locked", "u-sveta")

    # A manual turn right after is nobody's
    await _push(hass, "lockActionEvent", "1,1,0,0,0")
    await _push(hass, "state", "3")
    assert hass.states.get(LOCK).context.user_id is None

    # An unknown person entity: shown as written, no user
    await _push(hass, "lockActionEvent", "2,0,61042,0,0")
    event = hass.states.get(EVENT)
    assert (event.attributes["user"], event.context.user_id) == ("person.nobody", None)


async def test_ha_button_keeps_caller(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, hass_admin_user
) -> None:
    """Unlock pressed in HA: the lock's state changes stay the presser's, even
    when the lock answers after HA's own 5 s, and the Matter event (trigger
    171) that follows does not clear it."""
    await _setup_mqtt_only(
        hass, {"action_transport": "matter", "matter_lock": MATTER_LOCK}
    )
    # The Matter lock's unlock is mocked (it would mock ours too: lock.unlock is
    # one service), so the press goes through the integration's own service
    matter = async_mock_service(hass, "lock", "unlock")
    # HA's own context window shorter than the steps: only ours can carry it
    with patch("homeassistant.helpers.entity.CONTEXT_RECENT_TIME_SECONDS", 0.05):
        await hass.services.async_call(
            "nuki_pro",
            "lock_action",
            {"entity_id": LOCK, "action": "unlock"},
            blocking=True,
            context=Context(user_id=hass_admin_user.id),
        )
        assert [call.data for call in matter] == [{"entity_id": MATTER_LOCK}]
        await _push(hass, "lockActionEvent", "1,171,0,0,0")
        await _push(hass, "state", "2")
        await _push(hass, "state", "3")
    lock = hass.states.get(LOCK)
    assert (lock.state, lock.context.user_id) == ("unlocked", hass_admin_user.id)


async def test_presses(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> None:
    """Button and fob presses set to "no action": one event type per count."""
    await _setup_mqtt_only(hass, {"action_transport": "auto", "auth_labels": PEOPLE})
    presses = "event.porte_d_entree_button_and_fob_presses"
    await _push(hass, "lockActionEvent", "90,2,0,0,2")
    assert hass.states.get(presses).attributes["event_type"] == "button_press_2"
    await _push(hass, "lockActionEvent", "80,0,178887,0,1")
    state = hass.states.get(presses)
    assert state.attributes["event_type"] == "fob_press_1"
    assert state.attributes["user"] == "Серёжа"
    # A lock action or an unexpected count does not fire it
    before = state.state
    await _push(hass, "lockActionEvent", "1,2,0,0,1")
    await _push(hass, "lockActionEvent", "90,2,0,0,5")
    assert hass.states.get(presses).state == before


async def test_no_presses_entity_without_mqtt(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The presses come over MQTT only: no entity on a cloud-only lock."""
    mock_web_api(aioclient_mock)
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("event.porte_d_entree_activity") is not None
    assert hass.states.get("event.porte_d_entree_button_and_fob_presses") is None


async def test_problem(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> None:
    """One problem sensor: jam, calibration, batteries, MQTT down."""
    await _setup_mqtt_only(hass)
    problem = "binary_sensor.porte_d_entree_problem"
    assert hass.states.get(problem).state == "off"
    assert hass.states.get(problem).attributes["problems"] == []

    await _push(hass, "state", "254")
    await _push(hass, "batteryCritical", "true")
    state = hass.states.get(problem)
    assert state.state == "on"
    assert state.attributes["problems"] == ["motor_blocked", "battery_critical"]

    await _push(hass, "state", "0")
    await _push(hass, "batteryCritical", "false")
    await _push(hass, "connected", "false")
    state = hass.states.get(problem)
    assert state.state == "on"
    assert state.attributes["problems"] == ["uncalibrated", "mqtt_offline"]

    await _push(hass, "state", "1")
    await _push(hass, "connected", "true")
    assert hass.states.get(problem).state == "off"


async def test_matter_command_failed(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """A Matter command that fails fires command_failed and raises."""
    entry = await _setup_mqtt_only(
        hass, {"action_transport": "matter", "matter_lock": MATTER_LOCK}
    )

    async def _fail(call):
        raise HomeAssistantError("Matter node unreachable")

    hass.services.async_register("lock", "unlock", _fail)
    with pytest.raises(HomeAssistantError):
        await entry.runtime_data.async_lock_action(LockAction.UNLOCK)
    await hass.async_block_till_done()
    event = hass.states.get(EVENT).attributes
    assert event["event_type"] == "command_failed"
    assert event["completion"] == "Matter node unreachable"
    assert event["action"] == "command_failed"


async def test_accessories_mqtt_only(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """MQTT only: a lock without accessories gets no accessory entity.

    Retained topics of a real Smart Lock Ultra without keypad nor door sensor:
    keypadBatteryCritical=false, keypadMountingState=0, no doorsensorState.
    """
    entry = make_entry(use_mqtt=True, token=None)
    entry.add_to_hass(hass)
    with patch("custom_components.nuki_pro.coordinator.MQTT_INITIAL_WAIT", 0.01):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    bare = {
        key: value
        for key, value in RETAINED.items()
        if not key.startswith("doorsensorState")
    }
    bare["keypadMountingState"] = "0"
    for topic, payload in bare.items():
        async_fire_mqtt_message(hass, f"{MQTT_TOPIC}/{topic}", payload, retain=True)
    await asyncio.sleep(0.3)
    await hass.async_block_till_done()

    def _keys() -> set[str]:
        return {
            item.unique_id.removeprefix(f"{NUKI_ID}_")
            for item in er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            )
        }

    assert not {key for key in _keys() if "keypad" in key or "door" in key}

    # A Keypad 2 (mounted) and a door sensor show up: their entities are added
    await _push(hass, "keypadMountingState", "1")
    await _push(hass, "doorsensorState", "2")
    assert {"keypad_battery_critical", "keypad_tamper", "door"} <= _keys()


def test_parse_auth_labels() -> None:
    """The people list: comments, nobody, optional way; bad lines rejected."""
    from custom_components.nuki_pro.models import AuthLabel, parse_auth_labels

    assert parse_auth_labels(PEOPLE)[66368] == AuthLabel(person=None, via="сайт")
    assert parse_auth_labels(" 7 = Bob ") == {7: AuthLabel(person="Bob", via=None)}
    assert parse_auth_labels("") == {}
    for bad in ("Bob = 7", "7 Bob", "7 = ", "7 = -", "x7 = Bob"):
        with pytest.raises(ValueError):
            parse_auth_labels(bad)
