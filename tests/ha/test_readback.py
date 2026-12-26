"""Exercise disabled-polling recovery through the real Home Assistant scheduler."""

import asyncio
from datetime import timedelta
import threading

import pytest
from homeassistant.config_entries import ConfigEntryState, SOURCE_REAUTH
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from conftest import async_drain_scheduled_work
from test_entities import entity_for


async def test_disabled_initial_transport_failure_still_retries(hass, entry, client_factory, haven_api):
    from custom_components.haven.havenlighting.exceptions import TransportError

    hass.config_entries.async_update_entry(entry, pref_disable_polling=True)
    haven_api.error = TransportError("Connection lost")
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await async_drain_scheduled_work(hass)
    assert entry.state == ConfigEntryState.SETUP_RETRY
    await hass.config_entries.async_remove(entry.entry_id)
    await async_drain_scheduled_work(hass)


@pytest.mark.parametrize(
    "scenario",
    ["transport", "manual", "manual_first", "direct", "invalid", "auth", "removed", "polling_enabled"],
)
async def test_transport_failure_after_command(hass, loaded_entry, haven_api, scenario):
    """Only a failed automatic transport readback may retain a healthy snapshot."""
    from custom_components.haven.havenlighting.exceptions import (
        ApiError, AuthenticationError, TransportError,
    )

    if scenario != "polling_enabled":
        hass.config_entries.async_update_entry(loaded_entry, pref_disable_polling=True)
        assert await hass.config_entries.async_reload(loaded_entry.entry_id)
        await async_drain_scheduled_work(hass)
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    last_read = coordinator.last_inventory_success
    light = entity_for(hass)
    if scenario == "manual_first":
        assert await async_setup_component(hass, "homeassistant", {})
        await hass.services.async_call(
            "homeassistant", "update_entity", {"entity_id": light}, blocking=True
        )
    await hass.services.async_call("light", "turn_on", {"entity_id": light}, blocking=True)
    assert hass.states.get(light).state == "on"

    if scenario == "removed":
        haven_api.zones.clear()
    elif scenario == "auth":
        haven_api.error = AuthenticationError("login expired")
    elif scenario == "invalid":
        haven_api.error = ApiError("malformed inventory")
    else:
        haven_api.error = TransportError("connection lost")

    # Exercise both explicit entry points while the readback is still pending.
    if scenario == "manual":
        assert await async_setup_component(hass, "homeassistant", {})
        await hass.services.async_call(
            "homeassistant", "update_entity", {"entity_id": light}, blocking=True
        )
    elif scenario == "direct":
        await coordinator.async_refresh()

    now = dt_util.utcnow()
    async_fire_time_changed(hass, now + timedelta(seconds=6))
    await async_drain_scheduled_work(hass)
    haven_api.error = None
    if scenario != "transport":
        assert hass.states.get(light).state == "unavailable"
        if scenario == "auth":
            assert any(loaded_entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
        return

    assert coordinator.last_diagnostic_error["source"] == "inventory"
    assert coordinator.last_inventory_success == last_read
    assert hass.states.get(light).state == "on"
    before = len(haven_api.poll_calls)
    async_fire_time_changed(hass, now + timedelta(hours=1))
    await async_drain_scheduled_work(hass)
    assert len(haven_api.poll_calls) == before
    await hass.services.async_call("light", "turn_off", {"entity_id": light}, blocking=True)
    assert [path for _, path, _ in haven_api.command_calls] == ["/Commands/On", "/Commands/Off"]
    assert hass.states.get(light).state == "off"


@pytest.mark.parametrize("direct", [False, True])
async def test_manual_refresh_while_automatic_check_is_running(
    hass, loaded_entry, haven_api, monkeypatch, direct
):
    """A manual request must still see a transfer failure when HA merges reads."""
    from custom_components.haven.havenlighting.exceptions import TransportError

    hass.config_entries.async_update_entry(loaded_entry, pref_disable_polling=True)
    assert await hass.config_entries.async_reload(loaded_entry.entry_id)
    await async_drain_scheduled_work(hass)
    assert await async_setup_component(hass, "homeassistant", {})
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    light = entity_for(hass)
    await hass.services.async_call("light", "turn_on", {"entity_id": light}, blocking=True)

    started = asyncio.Event()
    release = threading.Event()

    def interrupted(method, path, **kwargs):
        assert method == "GET"
        hass.loop.call_soon_threadsafe(started.set)
        assert release.wait(10)
        raise TransportError("connection lost")

    monkeypatch.setattr(haven_api, "make_request", interrupted)
    now = dt_util.utcnow()
    async_fire_time_changed(hass, now + timedelta(seconds=6))
    waiter = None
    try:
        await asyncio.wait_for(started.wait(), 5)
        if direct:
            waiter = asyncio.create_task(coordinator.async_refresh())
            await asyncio.sleep(0)
            assert not waiter.done()
        else:
            await hass.services.async_call(
                "homeassistant", "update_entity", {"entity_id": light}, blocking=True
            )
    finally:
        release.set()
        if waiter is not None:
            await waiter
    await async_drain_scheduled_work(hass)
    async_fire_time_changed(hass, now + timedelta(seconds=12))
    await async_drain_scheduled_work(hass)
    assert not coordinator.last_update_success
    assert hass.states.get(light).state == "unavailable"
    assert coordinator.last_diagnostic_error["category"] == "transport_error"
