"""Config flow tests."""

from __future__ import annotations

from copy import deepcopy
from unittest.mock import AsyncMock, patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.mqtt import MqttServiceInfo
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.nuki_pro.const import (
    CONF_ACTION_TRANSPORT,
    CONF_API_TOKEN,
    CONF_AUTH_ENTITIES,
    CONF_MQTT_TOPIC,
    CONF_NUKI_ID,
    CONF_SCAN_INTERVAL,
    CONF_USE_MQTT,
    DOMAIN,
)

from .conftest import API, MQTT_TOPIC, NUKI_ID, SMARTLOCK, SMARTLOCK_ID, TOKEN, make_entry, mock_web_api

FLOW = "custom_components.nuki_pro.config_flow"


def _no_mqtt():
    return patch(f"{FLOW}._async_mqtt_ready", AsyncMock(return_value=False))


async def test_user_flow_web_only(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Token only, one lock, no MQTT integration: entry created directly."""
    mock_web_api(aioclient_mock)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    with _no_mqtt(), patch("custom_components.nuki_pro.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_TOKEN: f" {TOKEN} "}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Porte d'entrée"
    assert result["data"] == {
        CONF_NUKI_ID: NUKI_ID,
        "device_type": 5,
        "smartlock_id": SMARTLOCK_ID,
        CONF_API_TOKEN: TOKEN,
        CONF_USE_MQTT: False,
        CONF_MQTT_TOPIC: None,
    }
    assert result["result"].unique_id == NUKI_ID


async def test_user_flow_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Rejected token, then an account without lock."""
    aioclient_mock.get(f"{API}/smartlock", status=401)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "bad"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    opener = {**deepcopy(SMARTLOCK), "type": 2}
    aioclient_mock.get(f"{API}/smartlock", json=[opener])
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: TOKEN}
    )
    assert result["errors"] == {"base": "no_devices"}


async def test_user_flow_select_lock(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Several locks on the account: the user picks one."""
    other = {**deepcopy(SMARTLOCK), "smartlockId": (4 << 32) | 0x0BADCAFE, "type": 4, "name": "Garage"}
    aioclient_mock.get(f"{API}/smartlock", json=[deepcopy(SMARTLOCK), other])
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: TOKEN}
    )
    assert result["step_id"] == "select_lock"
    with _no_mqtt(), patch("custom_components.nuki_pro.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_NUKI_ID: "0BADCAFE"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Garage"
    assert result["data"]["device_type"] == 4


async def test_mqtt_discovery_flow(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The lock announces itself over MQTT; the token is still asked."""
    mock_web_api(aioclient_mock)
    info = MqttServiceInfo(
        topic=f"{MQTT_TOPIC}/deviceType",
        payload="5",
        qos=0,
        retain=True,
        subscribed_topic="nuki/+/deviceType",
        timestamp=0,
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_MQTT}, data=info
    )
    assert result["step_id"] == "user"
    with patch(f"{FLOW}._async_mqtt_ready", AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_TOKEN: TOKEN}
        )
    assert result["step_id"] == "mqtt_setup"
    with (
        patch(f"{FLOW}._async_probe_mqtt_topic", AsyncMock(return_value=True)),
        patch("custom_components.nuki_pro.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_USE_MQTT: True, CONF_MQTT_TOPIC: MQTT_TOPIC}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_USE_MQTT] is True
    assert result["data"][CONF_MQTT_TOPIC] == MQTT_TOPIC

    # An Opener announced on the same broker: ignored
    opener = MqttServiceInfo(
        topic="nuki/0BADCAFE/deviceType",
        payload="2",
        qos=0,
        retain=True,
        subscribed_topic="nuki/+/deviceType",
        timestamp=0,
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_MQTT}, data=opener
    )
    assert result["reason"] == "not_supported"

    # Same lock announced again: aborted
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_MQTT}, data=info
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


def _mqtt_only(found: dict[str, str], info: tuple[int | None, str | None]):
    """MQTT set up, `found` locks on the broker, `info` read from the lock."""
    return (
        patch(f"{FLOW}._async_mqtt_ready", AsyncMock(return_value=True)),
        patch(f"{FLOW}._async_scan_mqtt_locks", AsyncMock(return_value=found)),
        patch(f"{FLOW}._async_read_lock_info", AsyncMock(return_value=info)),
        patch("custom_components.nuki_pro.async_setup_entry", return_value=True),
    )


async def test_user_flow_mqtt_only(hass: HomeAssistant) -> None:
    """Empty token: the lock is picked on the broker, no Web API call."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    ready, scan, read, setup = _mqtt_only({NUKI_ID: MQTT_TOPIC}, (5, "Нижний"))
    with ready, scan, read, setup:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_TOKEN: "  "}
        )
        assert result["step_id"] == "mqtt_only"
        assert result["description_placeholders"] == {"found": "1"}
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_MQTT_TOPIC: f"{MQTT_TOPIC}/"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Нижний"
    assert result["data"] == {
        CONF_NUKI_ID: NUKI_ID,
        "device_type": 5,
        "smartlock_id": SMARTLOCK_ID,
        CONF_API_TOKEN: None,
        CONF_USE_MQTT: True,
        CONF_MQTT_TOPIC: MQTT_TOPIC,
    }
    assert result["result"].unique_id == NUKI_ID


async def test_mqtt_only_errors(hass: HomeAssistant) -> None:
    """Topic without a Nuki ID, silent topic, an Opener; no MQTT at all."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    ready, scan, _, _ = _mqtt_only({}, (None, None))
    with ready, scan:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["step_id"] == "mqtt_only"
        assert result["description_placeholders"] == {"found": "0"}
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_MQTT_TOPIC: "nuki/front"}
        )
        assert result["errors"] == {"base": "mqtt_topic_no_id"}
        for info, error in (((None, None), "mqtt_no_data"), ((2, "Opener"), "not_a_lock")):
            with patch(f"{FLOW}._async_read_lock_info", AsyncMock(return_value=info)):
                result = await hass.config_entries.flow.async_configure(
                    result["flow_id"], {CONF_MQTT_TOPIC: MQTT_TOPIC}
                )
            assert result["errors"] == {"base": error}

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with _no_mqtt():
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "mqtt_not_configured"


async def test_mqtt_discovery_mqtt_only(hass: HomeAssistant) -> None:
    """A discovered lock without token: its topic is proposed first."""
    info = MqttServiceInfo(
        topic=f"{MQTT_TOPIC}/deviceType",
        payload=b"5",
        qos=0,
        retain=True,
        subscribed_topic="nuki/+/deviceType",
        timestamp=0,
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_MQTT}, data=info
    )
    ready, scan, read, setup = _mqtt_only({"0BADCAFE": "nuki/0BADCAFE"}, (4, None))
    with ready, scan, read, setup:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["step_id"] == "mqtt_only"
        assert result["description_placeholders"] == {"found": "2"}
        schema = result["data_schema"].schema
        default = next(key for key in schema if key == CONF_MQTT_TOPIC).default()
        assert default == MQTT_TOPIC
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_MQTT_TOPIC: MQTT_TOPIC}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"Nuki {NUKI_ID}"
    assert result["data"]["device_type"] == 4
    assert result["data"]["smartlock_id"] == (4 << 32) | int(NUKI_ID, 16)


async def test_reconfigure_mqtt_only(hass: HomeAssistant) -> None:
    """Without a token, MQTT cannot be switched off."""
    entry = make_entry(use_mqtt=True, token=None)
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USE_MQTT: False}
    )
    assert result["errors"] == {"base": "web_or_mqtt"}
    with (
        patch(f"{FLOW}._async_mqtt_ready", AsyncMock(return_value=True)),
        patch(f"{FLOW}._async_probe_mqtt_topic", AsyncMock(return_value=True)),
        patch("custom_components.nuki_pro.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_USE_MQTT: True, CONF_MQTT_TOPIC: MQTT_TOPIC}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_API_TOKEN] is None


async def test_options_flow_matter(hass: HomeAssistant) -> None:
    """MQTT only: no cloud options; the Matter channel needs its entity."""
    entry = make_entry(use_mqtt=True, token=None)
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    schema = result["data_schema"].schema
    assert {str(key) for key in schema} == {
        CONF_ACTION_TRANSPORT,
        "matter_lock",
        "auth_labels",
    }
    transport = next(key for key in schema if key == CONF_ACTION_TRANSPORT)
    assert schema[transport].config["options"] == ["auto", "mqtt", "matter"]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_ACTION_TRANSPORT: "matter"}
    )
    assert result["errors"] == {"matter_lock": "matter_lock_required"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_ACTION_TRANSPORT: "mqtt", "auth_labels": "178887 Серёжа"},
    )
    assert result["errors"] == {"auth_labels": "auth_labels_invalid"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_ACTION_TRANSPORT: "matter", "matter_lock": "lock.porte_d_entree_matter"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {
        CONF_ACTION_TRANSPORT: "matter",
        "matter_lock": "lock.porte_d_entree_matter",
    }


async def test_reauth_flow(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A new token is stored."""
    mock_web_api(aioclient_mock)
    entry = make_entry()
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    with patch("custom_components.nuki_pro.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_TOKEN: "new-token"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_API_TOKEN] == "new-token"


async def test_options_flow(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Polling interval, channel and per-user switches."""
    mock_web_api(aioclient_mock)
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_SCAN_INTERVAL: 45.0, CONF_ACTION_TRANSPORT: "web", CONF_AUTH_ENTITIES: False},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.update_interval.total_seconds() == 45

    # Interval left empty: automatic again
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_SCAN_INTERVAL: 45.0, CONF_ACTION_TRANSPORT: "web", CONF_AUTH_ENTITIES: False},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options == {
        CONF_SCAN_INTERVAL: 45,
        CONF_ACTION_TRANSPORT: "web",
        CONF_AUTH_ENTITIES: False,
    }
    # Reloaded without the per-user switches
    assert hass.states.get("switch.porte_d_entree_access_alice") is None
