"""Exercise real HA service routing, debouncing, config flows, and unloads."""

import asyncio
from datetime import timedelta
import threading

import pytest

from homeassistant import config_entries
from homeassistant.helpers.debounce import Debouncer
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from conftest import async_drain_scheduled_work
from test_entities import entity_for


@pytest.mark.parametrize("outcome", ["accepted", "partial", "unload"])
async def test_cancel_in_flight_keeps_acknowledged_state_without_replay(
    hass, loaded_entry, haven_api, monkeypatch, outcome
):
    from custom_components.haven.havenlighting.exceptions import ApiError

    entity_id = entity_for(hass)
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    data = {"entity_id": entity_id}
    if outcome == "partial":
        # An earlier successful command already scheduled a reconciliation.
        await hass.services.async_call("light", "turn_off", data.copy(), blocking=True)
        data.update(brightness=204, color_temp_kelvin=4400)
    before = len(haven_api.poll_calls)
    in_flight = asyncio.Event()
    release = threading.Event()
    request = haven_api.make_request

    def hold_reply(method, path, **kwargs):
        if path in ("/Commands/On", "/Commands/SetColor"):
            hass.loop.call_soon_threadsafe(in_flight.set)
            assert release.wait(10)
            if outcome == "partial":
                raise ApiError("Color rejected")
        return request(method, path, **kwargs)

    monkeypatch.setattr(haven_api, "make_request", hold_reply)
    command = asyncio.create_task(
        hass.services.async_call("light", "turn_on", data, blocking=True)
    )
    try:
        await asyncio.wait_for(in_flight.wait(), 5)
        for _ in range(2):
            command.cancel()
            await asyncio.sleep(0)
            assert not command.done()
        if outcome == "unload":
            assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    finally:
        release.set()
        await asyncio.gather(command, return_exceptions=True)
    assert command.cancelled()
    if outcome == "unload":
        assert loaded_entry.entry_id not in hass.data["haven"]
        assert not next(iter(coordinator.data.values())).is_on
    else:
        state = hass.states.get(entity_id)
        assert state.state == "on"
        if outcome == "partial":
            assert state.attributes["brightness"] == 204
            assert state.attributes["color_temp_kelvin"] == 2700

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await async_drain_scheduled_work(hass)
    assert len(haven_api.poll_calls) == before + (0 if outcome == "unload" else 2)
    expected = ["/Commands/Off", "/Commands/Brightness"] if outcome == "partial" else ["/Commands/On"]
    assert [path for _, path, _ in haven_api.command_calls] == expected
    if outcome != "unload":
        await hass.services.async_call("light", "toggle", {"entity_id": entity_id}, blocking=True)
        assert haven_api.command_calls[-1][1] == "/Commands/Off"


async def test_cancel_while_waiting_for_command_lock_sends_nothing(hass, loaded_entry, haven_api):
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    async with coordinator._refresh_lock:
        command = asyncio.create_task(coordinator.async_send_commands(
            next(iter(coordinator.data)), [("turn_on", ())]
        ))
        await asyncio.sleep(0)
        command.cancel()
        with pytest.raises(asyncio.CancelledError):
            await command
    assert not haven_api.command_calls


async def test_real_debouncer_coalesces_command_burst(hass, loaded_entry, haven_api):
    from custom_components.haven.const import COMMAND_REFRESH_DELAY

    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    assert isinstance(coordinator._debounced_refresh, Debouncer)
    before = len(haven_api.poll_calls)
    entity_id = entity_for(hass)
    await hass.services.async_call(
        "light", "turn_on",
        {"entity_id": entity_id, "brightness": 128, "rgb_color": (0, 0, 255)},
        blocking=True,
    )
    await hass.services.async_call("light", "turn_off", {"entity_id": entity_id}, blocking=True)
    await hass.async_block_till_done()
    assert len(haven_api.poll_calls) == before

    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=COMMAND_REFRESH_DELAY + 1)
    )
    await async_drain_scheduled_work(hass)
    assert len(haven_api.poll_calls) == before + 2
    assert hass.states.get(entity_id).state == "off"


async def test_color_only_turn_on_explicitly_powers_an_off_light(
    hass, loaded_entry, haven_api
):
    entity_id = entity_for(hass)
    assert hass.states.get(entity_id).state == "off"
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": entity_id, "rgb_color": (0, 0, 255)}, blocking=True
    )
    commands = [call[1] for call in haven_api.command_calls]
    assert "/Commands/On" in commands
    assert "/Commands/SetColor" in commands
    assert hass.states.get(entity_id).state == "on"
    assert hass.states.get(entity_id).attributes["rgb_color"] == (33, 96, 255)


@pytest.mark.parametrize(
    ("parameters", "color_id"),
    [
        ({"rgb_color": (0, 0, 255)}, 25),
        ({"color_temp_kelvin": 3500}, 3),
        ({"effect": "Fire"}, 12),
    ],
)
async def test_color_turn_on_powers_device_despite_stale_cached_on_state(
    hass, loaded_entry, haven_api, parameters, color_id
):
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    haven_api.zones[0]["isOn"] = True
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    entity_id = entity_for(hass)
    assert hass.states.get(entity_id).state == "on"

    # The app or a schedule switches it off between coordinator polls.
    haven_api.zones[0]["isOn"] = False
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": entity_id, **parameters}, blocking=True
    )
    assert haven_api.zones[0]["isOn"] is True
    assert haven_api.zones[0]["colorId"] == color_id
    assert [call[1] for call in haven_api.command_calls] == [
        "/Commands/SetColor", "/Commands/On"
    ]
    assert hass.states.get(entity_id).state == "on"

    # Confirm the requested power persists when optimistic state is refreshed.
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "on"


@pytest.mark.parametrize("brightness", [128, 0])
async def test_brightness_power_actions_do_not_add_redundant_on(
    hass, loaded_entry, haven_api, brightness
):
    entity_id = entity_for(hass)
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": entity_id, "brightness": brightness}, blocking=True
    )
    expected = "/Commands/Brightness" if brightness else "/Commands/Off"
    assert [call[1] for call in haven_api.command_calls] == [expected]
    assert haven_api.zones[0]["isOn"] is bool(brightness)
    assert hass.states.get(entity_id).state == ("on" if brightness else "off")


async def test_unload_closes_client_cancels_timers_and_retains_account_budget(
    hass, loaded_entry, haven_api, client_factory
):
    from custom_components.haven.runtime import async_get_account_store

    accounts = await async_get_account_store(hass)
    gate = await accounts.async_get_gate(loaded_entry.data["email"])
    old_client = client_factory.clients[-1]
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": entity_for(hass)}, blocking=True
    )
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    before = len(haven_api.calls)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5, seconds=1))
    await async_drain_scheduled_work(hass)
    assert len(haven_api.calls) == before
    old_client.close.assert_called_once_with()
    assert loaded_entry.entry_id not in hass.data.get("haven", {})
    assert await accounts.async_get_gate(loaded_entry.data["email"]) is gate


async def test_real_reauth_flow_updates_password_and_reloads_same_entry(
    hass, loaded_entry, client_factory
):
    original = client_factory.clients[0]
    result = await hass.config_entries.flow.async_init(
        "haven",
        context={"source": config_entries.SOURCE_REAUTH, "entry_id": loaded_entry.entry_id},
        data=loaded_entry.data,
    )
    assert result["type"] == "form"
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"password": "replacement-password"}
    )
    await hass.async_block_till_done()
    assert result["type"] == "abort"
    assert result["reason"] == "reauth_successful"
    assert loaded_entry.data["password"] == "replacement-password"
    assert len(hass.config_entries.async_entries("haven")) == 1
    assert client_factory.clients[-1] is not original
    original.close.assert_called_once_with()
    assert all(client.request_gate is original.request_gate for client in client_factory.clients)
    assert hass.states.get(entity_for(hass)) is not None
