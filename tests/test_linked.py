"""Linked locks: two locks on one door, a trusted opening unlocks the other.

The lockActionEvent payloads are the ones seen on two real Smart Lock Ultra
(05.12.2026); each lock has its own authorization ids.
"""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
    async_mock_service,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from custom_components.nuki_pro.const import (
    CONF_API_TOKEN,
    CONF_DEVICE_TYPE,
    CONF_MQTT_TOPIC,
    CONF_NUKI_ID,
    CONF_USE_MQTT,
    DOMAIN,
)

pytestmark = pytest.mark.parametrize("expected_lingering_timers", [True])

UPPER, LOWER = "4E97D5CF", "5140E42F"
UPPER_MATTER, LOWER_MATTER = "lock.upper_matter", "lock.lower_matter"
UPPER_PEOPLE = """
178887 = Серёжа, фоб
239433 = Света, фоб
61042 = Серёжа, приложение
314733 = Света, приложение
66368 = —, сайт
"""
LOWER_PEOPLE = """
52929 = Серёжа, приложение
184340 = Света, приложение
103631 = —, сайт
"""


def _entry(nuki_id: str, name: str) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title=name,
        unique_id=nuki_id,
        data={
            CONF_NUKI_ID: nuki_id,
            CONF_DEVICE_TYPE: 5,
            CONF_API_TOKEN: None,
            CONF_USE_MQTT: True,
            CONF_MQTT_TOPIC: f"nuki/{nuki_id}",
        },
    )


async def _push(hass: HomeAssistant, nuki_id: str, topic: str, payload: str) -> None:
    async_fire_mqtt_message(hass, f"nuki/{nuki_id}/{topic}", payload)
    await asyncio.sleep(0.2)
    await hass.async_block_till_done()


@pytest.fixture
async def locks(hass: HomeAssistant, mqtt_mock: MqttMockHAClient):
    """Upper and lower lock, linked both ways, commands through Matter."""
    upper, lower = _entry(UPPER, "Верхний"), _entry(LOWER, "Нижний")
    for entry in (upper, lower):
        entry.add_to_hass(hass)
    for entry, other, matter, people in (
        (upper, lower, UPPER_MATTER, UPPER_PEOPLE),
        (lower, upper, LOWER_MATTER, LOWER_PEOPLE),
    ):
        hass.config_entries.async_update_entry(
            entry,
            options={
                "action_transport": "matter",
                "matter_lock": matter,
                "auth_labels": people,
                "linked_locks": [other.entry_id],
            },
        )
    with patch("custom_components.nuki_pro.coordinator.MQTT_INITIAL_WAIT", 0.01):
        # Setting up the domain loads both entries
        assert await hass.config_entries.async_setup(upper.entry_id)
        await hass.async_block_till_done()
    assert lower.state is ConfigEntryState.LOADED
    for nuki_id in (UPPER, LOWER):
        for topic, payload in (
            ("deviceType", "5"),
            ("connected", "true"),
            ("state", "1"),
            ("mode", "2"),
        ):
            async_fire_mqtt_message(hass, f"nuki/{nuki_id}/{topic}", payload, retain=True)
    await asyncio.sleep(0.2)
    await hass.async_block_till_done()
    calls = async_mock_service(hass, "lock", "unlock")
    return upper, lower, calls


def _targets(calls) -> list[str]:
    return [call.data["entity_id"] for call in calls]


def _reset_guards(*entries: MockConfigEntry) -> None:
    for entry in entries:
        entry.runtime_data._link_guard_until = 0.0


@pytest.mark.parametrize(
    ("payload", "opens"),
    [
        ("3,0,178887,0,0", True),  # unlatch, Серёжа's fob
        ("1,0,239433,0,0", True),  # unlock, Света's fob
        ("1,0,61042,0,0", True),  # Серёжа's app
        ("3,0,314733,0,0", True),  # Света's app
        ("1,0,66368,0,0", True),  # Nuki Web
        ("1,2,0,0,1", True),  # the lock button
        ("1,1,0,0,0", False),  # by hand: thumb turn or key
        ("1,171,0,0,0", False),  # a Matter command
        ("1,172,0,0,0", False),  # an MQTT command
        ("1,0,52929,0,0", False),  # unknown here (the lower lock's id)
        ("2,0,178887,0,0", False),  # locking
        ("4,0,178887,0,0", False),  # Lock 'n' Go
    ],
)
async def test_upper_opens_lower(hass: HomeAssistant, locks, payload, opens) -> None:
    """Only a trusted unlock or unlatch passes on."""
    _, _, calls = locks
    await _push(hass, UPPER, "lockActionEvent", payload)
    assert _targets(calls) == ([LOWER_MATTER] if opens else [])


async def test_no_ping_pong(hass: HomeAssistant, locks) -> None:
    """The lower lock opened by the upper one does not open it back."""
    upper, lower, calls = locks
    await _push(hass, UPPER, "lockActionEvent", "1,0,61042,0,0")
    assert _targets(calls) == [LOWER_MATTER]
    # The lower lock reports its opening; even a trusted one is not passed back
    await _push(hass, LOWER, "lockActionEvent", "1,2,0,0,1")
    assert _targets(calls) == [LOWER_MATTER]

    # Later, the lower lock's own button opens the upper one
    _reset_guards(upper, lower)
    await _push(hass, LOWER, "lockActionEvent", "1,2,0,0,1")
    assert _targets(calls) == [LOWER_MATTER, UPPER_MATTER]


async def test_lower_opening_is_the_same_persons(hass: HomeAssistant, locks) -> None:
    """Серёжа (an HA person by that name) opens the upper lock with his fob:
    the lower lock's opening, a Matter command, is written in his context."""
    hass.states.async_set(
        "person.sergei",
        "home",
        {"friendly_name": "Серёжа", "user_id": "u-sergei"},
    )
    # HA's own context window shorter than the steps: only ours can carry it
    with patch("homeassistant.helpers.entity.CONTEXT_RECENT_TIME_SECONDS", 0.05):
        await _push(hass, UPPER, "lockActionEvent", "3,0,178887,0,0")
        await _push(hass, LOWER, "lockActionEvent", "1,171,0,0,0")
        await _push(hass, LOWER, "state", "3")
    lower = hass.states.get("lock.nizhnii")
    assert (lower.state, lower.context.user_id) == ("unlocked", "u-sergei")


async def test_already_open_left_alone(hass: HomeAssistant, locks) -> None:
    """A linked lock already unlocked gets no command."""
    _, _, calls = locks
    await _push(hass, LOWER, "state", "3")
    await _push(hass, UPPER, "lockActionEvent", "3,0,178887,0,0")
    assert calls == []


async def test_retained_event_not_passed_on(hass: HomeAssistant, locks) -> None:
    """An old event replayed by the broker opens nothing."""
    _, _, calls = locks
    async_fire_mqtt_message(
        hass, f"nuki/{UPPER}/lockActionEvent", "3,0,178887,0,0", retain=True
    )
    await asyncio.sleep(0.2)
    await hass.async_block_till_done()
    assert calls == []
