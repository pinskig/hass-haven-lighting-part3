"""Registry call counts and failure categories checked at the HA boundary."""

import pytest
from homeassistant.exceptions import HomeAssistantError

from conftest import async_drain_scheduled_work


async def test_registry_passes_and_rename_counts(hass, entry, client_factory, haven_api, monkeypatch):
    from custom_components import haven
    from custom_components.haven import registry
    from homeassistant.helpers import device_registry as dr

    calls, renames = [], []
    real = registry.async_prepare_registries

    def prepare(*args, **kwargs):
        calls.append(kwargs.get("new_targets"))
        return real(*args, **kwargs)

    monkeypatch.setattr(haven, "async_prepare_registries", prepare)
    monkeypatch.setattr(registry, "async_prepare_registries", prepare)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await async_drain_scheduled_work(hass)
    try:
        coordinator = hass.data["haven"][entry.entry_id]["coordinators"][0]
        initial = len(calls)
        haven_api.zones.append(haven_api.zone(102, "Second"))
        await coordinator.async_refresh()
        await async_drain_scheduled_work(hass)
        added = len(calls) - initial
        assert len(hass.states.async_all("light")) == 2
        assert len(hass.states.async_all("select")) == 4
        original = dr.DeviceRegistry.async_update_device

        def update(self, device_id, **kw):
            if kw.get("name") == "Third":
                renames.append(device_id)
            return original(self, device_id, **kw)

        monkeypatch.setattr(dr.DeviceRegistry, "async_update_device", update)
        haven_api.zones[-1]["name"] = "Third"
        await coordinator.async_refresh()
        await async_drain_scheduled_work(hass)
        assert len(set(renames)) == 1
        assert dr.async_get(hass).async_get(renames[0]).name == "Third"
        assert (initial, added, len(renames)) == (1, 1, 1)
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await async_drain_scheduled_work(hass)


async def test_reported_command_failure_is_not_a_transport_failure(
    hass, loaded_entry, haven_api, monkeypatch
):
    from custom_components.haven.diagnostics import async_get_config_entry_diagnostics

    entity = hass.states.async_all("light")[0].entity_id
    monkeypatch.setattr(haven_api, "make_request", lambda *a, **kw: {"success": False})
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("light", "turn_on", {"entity_id": entity}, blocking=True)
    result = await async_get_config_entry_diagnostics(hass, loaded_entry)
    assert result["last_error"]["source"] == "command"
    assert result["last_error"]["category"] == "api_error"


async def test_late_subscriber_gets_returning_target_once(hass, loaded_entry, haven_api):
    from custom_components.haven.registry import async_watch_inventory

    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    initial = list(coordinator.data)
    record = haven_api.zones.pop()
    await coordinator.async_refresh()
    await async_drain_scheduled_work(hass)
    seen = []
    async_watch_inventory(hass, loaded_entry, coordinator, seen.extend)
    assert not seen
    for zones in ([record], [], [record]):
        haven_api.zones = zones
        await coordinator.async_refresh()
        await async_drain_scheduled_work(hass)
        assert seen == initial
