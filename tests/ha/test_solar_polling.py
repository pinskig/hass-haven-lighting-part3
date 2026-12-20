"""Exercise locally calculated solar cadence through actual Home Assistant."""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import sun
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from conftest import LOCATION_ID, async_drain_scheduled_work
from test_entities import entity_for
from test_request_budgets import (
    budget_transport, gate_clock, hass_config_dir, hass_storage, real_clients,
    real_loaded_entry, throttle_command,
)

from custom_components.haven.const import CONF_SOLAR_POLLING
from custom_components.haven.solar_polling import solar_poll_interval


def stamp(hour, minute=0):
    return datetime(2026, 6, 1, hour, minute, tzinfo=timezone.utc)


@pytest.mark.parametrize(("now", "minutes"), [
    (stamp(0), 5), (stamp(6), 5), (stamp(6, 29), 5), (stamp(6, 30), 15),
    (stamp(12), 15), (stamp(17, 18), 12), (stamp(17, 29), 5),
    (stamp(17, 30), 5), (stamp(18), 5), (stamp(23, 50), 5),
])
def test_solar_boundaries_use_home_assistant_local_date(monkeypatch, now, minutes):
    calls = []

    def event(_hass, name, day):
        calls.append((name, day))
        return {"sunrise": stamp(6), "sunset": stamp(18)}[name]

    monkeypatch.setattr(sun, "get_astral_event_date", event)
    hass = SimpleNamespace(config=SimpleNamespace(time_zone="America/Los_Angeles"))
    assert solar_poll_interval(hass, now) == timedelta(minutes=minutes)
    local_day = date(2026, 5, 31) if now.hour < 7 else date(2026, 6, 1)
    assert calls == [("sunrise", local_day), ("sunset", local_day)]


def test_unknown_polar_or_invalid_time_falls_back(monkeypatch):
    hass = SimpleNamespace(config=SimpleNamespace(time_zone="UTC"))
    monkeypatch.setattr(sun, "get_astral_event_date", lambda *_: None)
    assert solar_poll_interval(hass, stamp(12)) == timedelta(minutes=5)
    assert solar_poll_interval(hass, stamp(12).replace(tzinfo=None)) == timedelta(minutes=5)

    def failed(*_):
        raise ValueError("No solar event today")

    monkeypatch.setattr(sun, "get_astral_event_date", failed)
    assert solar_poll_interval(hass, stamp(12)) == timedelta(minutes=5)
    hass.config.time_zone = "invalid/tz"
    assert solar_poll_interval(hass, stamp(12)) == timedelta(minutes=5)


def test_actual_home_assistant_solar_helper_without_sun_entity(hass):
    hass.config.latitude = 0
    hass.config.longitude = 0
    hass.config.time_zone = "UTC"
    assert hass.states.get("sun.sun") is None
    assert solar_poll_interval(hass, stamp(12)) == timedelta(minutes=15)
    assert solar_poll_interval(hass, stamp(0)) == timedelta(minutes=5)


async def test_options_cadence_and_command_refresh_without_extra_reads(
    hass, real_loaded_entry, haven_api, budget_transport, gate_clock, monkeypatch,
):
    entry = real_loaded_entry.entry
    coordinator = hass.data["haven"][entry.entry_id]["coordinators"][0]
    assert coordinator.update_interval == timedelta(minutes=5)

    monkeypatch.setattr(
        "custom_components.haven.coordinator.solar_poll_interval",
        lambda *_: timedelta(minutes=15),
    )
    before = len(budget_transport.calls)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert flow["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {CONF_SOLAR_POLLING: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await async_drain_scheduled_work(hass)
    assert entry.options[CONF_SOLAR_POLLING]
    assert len(budget_transport.calls) == before
    assert coordinator.update_interval == timedelta(minutes=5)

    await coordinator.async_refresh()
    await async_drain_scheduled_work(hass)
    reads = [
        ("GET", f"/LightAndZones/OrderedList/{LOCATION_ID}"),
        ("GET", f"/Group/AllGroupsByLocation/{LOCATION_ID}"),
    ]
    assert [(method, path) for _, method, path in budget_transport.calls[before:]] == reads
    assert coordinator.update_interval == timedelta(minutes=15)

    before = len(budget_transport.calls)
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": entity_for(hass)}, blocking=True,
    )
    await async_drain_scheduled_work(hass)
    assert [(method, path) for _, method, path in budget_transport.calls[before:]] == [
        ("POST", "/Commands/On"),
    ]
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await async_drain_scheduled_work(hass)
    assert [(method, path) for _, method, path in budget_transport.calls[before:]] == [
        ("POST", "/Commands/On"), *reads,
    ]
    assert coordinator.update_interval == timedelta(minutes=15)

    # A failed provider command queues a local-gated refresh; the 15-minute
    # solar cadence never overrides the actual provider wait.
    before = len(budget_transport.calls)
    budget_transport.command_retry_after = 1800
    await throttle_command(hass, real_loaded_entry, budget_transport, 429, expected_delay=1800)
    await async_drain_scheduled_work(hass)
    gate_clock.wall += 6
    gate_clock.monotonic += 6
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=12))
    await async_drain_scheduled_work(hass)
    assert len(budget_transport.calls) == before + 1
    assert coordinator.update_interval == timedelta(seconds=1794)

    gate_clock.wall += 1800
    gate_clock.monotonic += 1800
    budget_transport.command_status = None
    await coordinator.async_refresh()
    await async_drain_scheduled_work(hass)
    assert coordinator.update_interval == timedelta(minutes=15)
    assert [(method, path) for _, method, path in budget_transport.calls[before:]] == [
        ("POST", "/Commands/On"), *reads,
    ]

    before = len(budget_transport.calls)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        flow["flow_id"], {CONF_SOLAR_POLLING: False}
    )
    await async_drain_scheduled_work(hass)
    assert len(budget_transport.calls) == before
    await coordinator.async_refresh()
    await async_drain_scheduled_work(hass)
    assert coordinator.update_interval == timedelta(minutes=5)
