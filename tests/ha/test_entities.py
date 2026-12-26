"""Entity, inventory, and migration tests executed by the real HA platform."""

from dataclasses import FrozenInstanceError
from datetime import timedelta
from unittest.mock import Mock

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from conftest import ACCOUNT_ID, LOCATION_ID, async_drain_scheduled_work


def entity_for(hass, *, kind="zone", remote_id=101):
    unique = f"haven:{ACCOUNT_ID}:{LOCATION_ID}:{kind}:{remote_id}"
    result = er.async_get(hass).async_get_entity_id("light", "haven", unique)
    assert result is not None, unique
    return result


async def test_real_setup_preserves_six_digit_controller(hass, caplog, loaded_entry):
    registry = dr.async_get(hass)
    controller = next(
        (device for device in dr.async_entries_for_config_entry(registry, loaded_entry.entry_id)
         if ("haven", f"haven:{ACCOUNT_ID}:location:{LOCATION_ID}") in device.identifiers),
        None,
    )
    assert controller is not None
    entity = er.async_get(hass).async_get(entity_for(hass))
    child = registry.async_get(entity.device_id)
    assert child.via_device_id == controller.id
    assert hass.states.get(entity.entity_id).state == "off"
    assert not any(
        "uses `device_registry.devices` as a mapping" in record.getMessage()
        for record in caplog.get_records("setup")
    )


@pytest.fixture
def other_entry(hass):
    other_entry = MockConfigEntry(
        domain="haven",
        title="Other Haven entry",
        unique_id="other@example.invalid",
        data={"email": "other@example.invalid", "password": "other-password"},
        disabled_by=ConfigEntryDisabler.USER,
    )
    other_entry.add_to_hass(hass)
    return other_entry


@pytest.mark.parametrize(
    "identifier",
    [
        f"haven:{ACCOUNT_ID}:location:{LOCATION_ID}",
        f"haven:{ACCOUNT_ID}:{LOCATION_ID}:zone:101",
    ],
    ids=["controller", "zone"],
)
async def test_setup_preserves_devices_owned_by_another_entry(
    hass, entry, client_factory, identifier, other_entry
):
    registry = dr.async_get(hass)
    area = ar.async_get(hass).async_create("Existing garden")
    original = registry.async_get_or_create(
        config_entry_id=other_entry.entry_id,
        identifiers={("haven", identifier)},
        name="Existing device",
        manufacturer="Haven",
    )
    registry.async_update_device(
        original.id, name_by_user="Keep my device name", area_id=area.id
    )

    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert dr.async_entries_for_config_entry(registry, entry.entry_id) == []
    assert [
        device.id for device in dr.async_entries_for_config_entry(registry, other_entry.entry_id)
    ] == [original.id]
    preserved = registry.async_get(original.id)
    assert preserved.identifiers == {("haven", identifier)}
    assert preserved.name_by_user == "Keep my device name"
    assert preserved.area_id == area.id


@pytest.mark.parametrize("suffix", ["white_temperature", "color_preset"])
async def test_setup_preserves_detached_selector_owned_by_another_entry(
    hass, entry, client_factory, other_entry, suffix
):
    entities = er.async_get(hass)
    original = entities.async_get_or_create(
        "select", "haven", f"haven:{ACCOUNT_ID}:{LOCATION_ID}:zone:101:{suffix}",
        config_entry=other_entry, suggested_object_id="preserve_selector",
    )
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entities.async_get(original.entity_id) == original
    assert not dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert not er.async_entries_for_config_entry(entities, entry.entry_id)


@pytest.mark.parametrize("conflict", ["device", "selector"])
async def test_late_conflict_isolated_and_retried_on_registry_change(
    hass, loaded_entry, haven_api, other_entry, caplog, conflict
):
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    uid = f"haven:{ACCOUNT_ID}:{LOCATION_ID}:zone:102"
    if conflict == "device":
        original = devices.async_get_or_create(
            config_entry_id=other_entry.entry_id, identifiers={("haven", uid)},
            name="Keep this device", manufacturer="Haven",
        )
    else:
        original = entities.async_get_or_create(
            "select", "haven", f"{uid}:color_preset", config_entry=other_entry,
            suggested_object_id="keep_this_selector",
        )
    haven_api.zones[0]["isOn"] = True
    haven_api.zones.extend([haven_api.zone(102, "Conflict"), haven_api.zone(103, "Safe")])
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity_for(hass)).state == "on"
    assert hass.states.get(entity_for(hass, remote_id=103)).state == "off"
    assert entities.async_get_entity_id("light", "haven", uid) is None
    assert entities.async_get_entity_id("select", "haven", f"{uid}:white_temperature") is None

    await hass.services.async_call(
        "light", "turn_off", {"entity_id": entity_for(hass)}, blocking=True
    )
    assert hass.states.get(entity_for(hass)).state == "off"
    assert sum("Skipping Haven discovery" in record.getMessage() for record in caplog.records) == 1

    # An unchanged inventory would suppress coordinator listeners. Releasing
    # the row alone should allow both platforms to discover the blocked zone.
    before = len(haven_api.calls)
    if conflict == "device":
        assert devices.async_get(original.id) == original
        devices.async_remove_device(original.id)
    else:
        assert entities.async_get(original.entity_id) == original
        entities.async_remove(original.entity_id)
    await hass.async_block_till_done()
    assert len(haven_api.calls) == before
    assert hass.states.get(entity_for(hass, remote_id=102)).state == "off"
    for suffix in ("white_temperature", "color_preset"):
        selector = entities.async_get_entity_id("select", "haven", f"{uid}:{suffix}")
        assert entities.async_get(selector).config_entry_id == loaded_entry.entry_id


async def test_same_number_zone_and_group_get_distinct_entities(
    hass, entry, client_factory, haven_api
):
    haven_api.groups = [haven_api.group(101, "Overlapping group")]
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    zone = entity_for(hass)
    group = entity_for(hass, kind="group")
    assert zone != group
    assert er.async_get(hass).async_get(zone).device_id != er.async_get(hass).async_get(group).device_id
    await hass.services.async_call("light", "turn_on", {"entity_id": group}, blocking=True)
    assert haven_api.command_calls[-1][2]["json"]["type"] == "Group"
    assert haven_api.zones[0]["isOn"] is False


async def test_color_state_follows_server_snapshot(
    hass, loaded_entry, haven_api
):
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    haven_api.zones[0].update(isOn=True, colorId=1)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(entity_for(hass))
    assert state.attributes["color_mode"] == "color_temp"
    assert state.attributes["color_temp_kelvin"] == 2700

    haven_api.zones[0]["colorId"] = 25
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(entity_for(hass))
    assert state.attributes["color_mode"] == "rgb"
    assert state.attributes["rgb_color"] == (33, 96, 255)


@pytest.mark.parametrize(
    ("color_id", "rgb"),
    [(12, (255, 21, 0)), (17, (255, 120, 0)), (24, None)],
)
async def test_named_color_state_preserves_brightness(
    hass, loaded_entry, haven_api, color_id, rgb
):
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    haven_api.zones[0].update(isOn=True, lightBrightnessId=5, colorId=color_id)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(entity_for(hass))
    assert state.attributes["effect"] is None
    assert state.attributes["effect_list"] is None
    assert state.attributes["color_mode"] == "rgb"
    assert state.attributes["brightness"] == 128
    assert state.attributes["rgb_color"] == rgb
    assert state.attributes["color_temp_kelvin"] is None

    # Brightness changes preserve the exact static preset and its RGB metadata.
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": state.entity_id, "brightness": 204}, blocking=True
    )
    state = hass.states.get(state.entity_id)
    assert state.attributes["effect"] is None
    assert state.attributes["color_mode"] == "rgb"
    assert state.attributes["rgb_color"] == rgb
    assert state.attributes["brightness"] == 204
    assert haven_api.zones[0]["colorId"] == color_id


@pytest.mark.parametrize(
    ("color_id", "pattern"),
    [(33, "Warm Colors"), (34, "Cool Colors"), (35, "All Colors")],
)
async def test_native_pattern_inventory_reports_name_without_advertising_controls(
    hass, loaded_entry, haven_api, color_id, pattern
):
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    haven_api.zones[0].update(isOn=True, lightBrightnessId=5, colorId=color_id)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(entity_for(hass))
    assert state.attributes["effect"] == pattern
    assert state.attributes["effect_list"] is None
    assert state.attributes["color_mode"] == "brightness"
    assert state.attributes["brightness"] == 128
    assert state.attributes["rgb_color"] is None
    assert state.attributes["color_temp_kelvin"] is None


@pytest.mark.parametrize("color_id", [None, 999])
async def test_unmapped_color_state_remains_unknown(
    hass, loaded_entry, haven_api, color_id
):
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    haven_api.zones[0].update(isOn=True, colorId=color_id)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(entity_for(hass))
    assert state.state == "on"
    assert state.attributes["color_mode"] == "unknown"
    assert state.attributes["effect"] is None
    assert state.attributes["rgb_color"] is None
    assert state.attributes["color_temp_kelvin"] is None


async def test_inventory_add_remove_return_and_rename(hass, loaded_entry, haven_api):
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    original_id = entity_for(hass)
    original_registry = er.async_get(hass).async_get(original_id)
    haven_api.zones.append(haven_api.zone(102, "New zone"))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity_for(hass, remote_id=102)) is not None

    haven_api.zones = [record for record in haven_api.zones if record["id"] != 101]
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(original_id).state == "unavailable"
    assert er.async_get(hass).async_get(original_id).id == original_registry.id

    haven_api.zones.append(haven_api.zone(101, "Renamed zone", is_on=True))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(original_id)
    assert state.state == "on"
    assert "Renamed zone" in state.name
    assert er.async_get(hass).async_get(original_id).id == original_registry.id


async def test_empty_initial_inventory_still_discovers_later_targets(
    hass, entry, client_factory, haven_api
):
    haven_api.zones = []
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    haven_api.zones.append(haven_api.zone(103, "First zone"))
    # With no entities, only the platform inventory listener can keep the real
    # coordinator timer alive. Exercise that timer instead of forcing a refresh.
    before = len(haven_api.poll_calls)
    now = dt_util.utcnow()
    async_fire_time_changed(hass, now + timedelta(minutes=4))
    await async_drain_scheduled_work(hass)
    assert len(haven_api.poll_calls) == before

    async_fire_time_changed(hass, now + timedelta(minutes=5, seconds=1))
    await async_drain_scheduled_work(hass)
    assert len(haven_api.poll_calls) == before + 2
    assert hass.states.get(entity_for(hass, remote_id=103)) is not None


async def test_immutable_snapshots_suppress_only_unchanged_updates(
    hass, loaded_entry, haven_api
):
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    previous = coordinator.data
    key = next(iter(previous))
    observer = Mock()
    remove = coordinator.async_add_listener(observer)
    try:
        await coordinator.async_refresh()
        assert coordinator.data == previous
        observer.assert_not_called()
        haven_api.zones[0]["isOn"] = True
        await coordinator.async_refresh()
        assert previous[key].is_on is False
        assert coordinator.data[key].is_on is True
        observer.assert_called_once()
        with pytest.raises(FrozenInstanceError):
            previous[key].is_on = True
    finally:
        remove()


async def test_one_power_change_only_writes_the_affected_light(
    hass, loaded_entry, haven_api, monkeypatch
):
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    haven_api.zones.extend(haven_api.zone(i, f"Garden {i}") for i in range(102, 111))
    await coordinator.async_refresh()
    await async_drain_scheduled_work(hass)
    assert len(hass.states.async_all("light")) == 10
    assert len(hass.states.async_all("select")) == 20

    writes = []
    original_write = Entity.async_write_ha_state

    def record_write(entity):
        if getattr(entity, "coordinator", None) is coordinator:
            writes.append(entity.entity_id)
        original_write(entity)

    monkeypatch.setattr(Entity, "async_write_ha_state", record_write)
    haven_api.zones[0]["isOn"] = True
    await coordinator.async_refresh()
    await async_drain_scheduled_work(hass)
    assert writes == [entity_for(hass)]
    assert hass.states.get(entity_for(hass)).state == "on"


async def test_duplicate_inventory_log_omits_ids_and_entities_recover(
    hass, loaded_entry, haven_api, caplog
):
    coordinator = hass.data["haven"][loaded_entry.entry_id]["coordinators"][0]
    entities = hass.states.async_all("light") + hass.states.async_all("select")
    previous = {state.entity_id: state.state for state in entities}
    duplicate = haven_api.zone(9876543, "Duplicate")
    haven_api.zones.extend([duplicate, duplicate])
    await coordinator.async_refresh()
    errors = [message for message in caplog.messages if "Duplicate Haven" in message]
    assert errors
    for message in errors:
        assert str(LOCATION_ID) not in message
        assert str(duplicate["id"]) not in message
    assert all(hass.states.get(key).state == "unavailable" for key in previous)

    # Availability must change even when every light attribute is identical.
    del haven_api.zones[-2:]
    await coordinator.async_refresh()
    assert {key: hass.states.get(key).state for key in previous} == previous


async def test_legacy_migration_keeps_entity_id_device_id_and_user_metadata(
    hass, entry, client_factory
):
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    area = ar.async_get(hass).async_create("Garden")
    controller = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("haven", str(LOCATION_ID))},
        name="Existing location",
        manufacturer="Haven",
        model="Haven Controller/Location",
    )
    old_device = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("haven", "101")},
        name="Existing device",
        manufacturer="Haven",
        model="Haven Zone",
    )
    devices.async_update_device(
        old_device.id, area_id=area.id, name_by_user="My garden light", via_device_id=controller.id
    )
    old_entity = entities.async_get_or_create(
        "light", "haven", "haven_light_101",
        config_entry=entry,
        device_id=old_device.id,
        suggested_object_id="preserve_this_entity_id",
    )
    entities.async_update_entity(old_entity.entity_id, name="Custom entity name")

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    migrated = entities.async_get(entity_for(hass))
    assert migrated.entity_id == old_entity.entity_id
    assert migrated.device_id == old_device.id
    assert migrated.name == "Custom entity name"
    migrated_device = devices.async_get(old_device.id)
    assert migrated_device.name_by_user == "My garden light"
    assert migrated_device.area_id == area.id
    assert migrated_device.via_device_id == controller.id
    assert devices.async_get(controller.id) is not None


@pytest.mark.parametrize(
    "controller_case", ["foreign_owner", "multiple_locations", "foreign_account"]
)
async def test_legacy_migration_requires_one_owned_controller_identity(
    hass, entry, client_factory, other_entry, controller_case
):
    """A matching raw number alone cannot establish which location was intended."""
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    owner = other_entry if controller_case == "foreign_owner" else entry
    identifiers = {("haven", str(LOCATION_ID))}
    if controller_case == "multiple_locations":
        identifiers.add(("haven", str(LOCATION_ID + 1)))
    elif controller_case == "foreign_account":
        identifiers.add(("haven", f"haven:other:location:{LOCATION_ID}"))
    controller = devices.async_get_or_create(
        config_entry_id=owner.entry_id, identifiers=identifiers,
        name="Existing location", model="Haven Controller/Location",
    )
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("haven", "101")},
        name="Existing zone", model="Haven Zone",
    )
    devices.async_update_device(device.id, via_device_id=controller.id)
    original = entities.async_get_or_create(
        "light", "haven", "haven_light_101", config_entry=entry,
        device_id=device.id, suggested_object_id="keep_existing_zone",
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert devices.async_get(controller.id).identifiers == identifiers
    assert devices.async_get(device.id).via_device_id == controller.id
    assert devices.async_get(device.id).identifiers == {("haven", "101")}
    assert entities.async_get(original.entity_id).unique_id == "haven_light_101"
    assert entities.async_get(original.entity_id).device_id == device.id
    assert entity_for(hass) != original.entity_id
    assert hass.states.get(entity_for(hass)).state == "off"


async def test_ambiguous_legacy_identity_is_retained_without_guessing(
    hass, entry, client_factory, haven_api
):
    haven_api.groups = [haven_api.group(101, "Same-number group")]
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    old_device = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("haven", "101")},
        name="Ambiguous old device",
        manufacturer="Haven",
        model="Haven",
    )
    old_entity = entities.async_get_or_create(
        "light", "haven", "haven_light_101",
        config_entry=entry, device_id=old_device.id,
        suggested_object_id="keep_ambiguous_entity",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entities.async_get(old_entity.entity_id).unique_id == "haven_light_101"
    assert devices.async_get(old_device.id) is not None
    assert entity_for(hass) != old_entity.entity_id
    assert entity_for(hass, kind="group") != old_entity.entity_id


async def test_initially_missing_legacy_target_migrates_when_it_returns(
    hass, entry, client_factory, haven_api
):
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    controller = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("haven", str(LOCATION_ID))},
        name="Existing location", manufacturer="Haven", model="Haven Controller/Location",
    )
    old_device = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("haven", "101")},
        name="Temporarily absent zone", manufacturer="Haven", model="Haven Zone",
    )
    devices.async_update_device(old_device.id, via_device_id=controller.id)
    old_entity = entities.async_get_or_create(
        "light", "haven", "haven_light_101",
        config_entry=entry, device_id=old_device.id,
        suggested_object_id="preserve_missing_zone",
    )
    haven_api.zones = []
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entities.async_get(old_entity.entity_id) is not None
    assert devices.async_get(old_device.id) is not None

    haven_api.zones = [haven_api.zone(101, "Returned zone")]
    coordinator = hass.data["haven"][entry.entry_id]["coordinators"][0]
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert entity_for(hass) == old_entity.entity_id
    assert entities.async_get(old_entity.entity_id).device_id == old_device.id
    assert hass.states.get(old_entity.entity_id).state == "off"


async def test_upgrade_preserves_existing_haven_devices_with_foreign_composite_ids(
    hass, entry, client_factory, other_entry
):
    """Start the real entry over existing 1.0.18-shaped registry records."""
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    controller_uid = f"haven:{ACCOUNT_ID}:location:{LOCATION_ID}"
    target_uid = f"haven:{ACCOUNT_ID}:{LOCATION_ID}:zone:101"
    foreign_ids = {
        ("other", "vendor-identifier", "scope"),
        ("haven", controller_uid, "different-scope"),
        ("haven", target_uid, "different-scope"),
    }
    unrelated = devices.async_get_or_create(
        config_entry_id=other_entry.entry_id, identifiers=foreign_ids, name="Unrelated",
    )
    controller = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("haven", controller_uid)},
        model="Haven Controller/Location", name="Existing controller",
    )
    light_device = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("haven", target_uid)},
        model="Haven Zone", name="Existing zone",
    )
    devices.async_update_device(light_device.id, name_by_user="Keep me", via_device_id=controller.id)
    old_light = entities.async_get_or_create(
        "light", "haven", target_uid, config_entry=entry, device_id=light_device.id,
        suggested_object_id="existing_test_haven",
    )

    assert devices.async_get(unrelated.id).identifiers == foreign_ids
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entity_for(hass) == old_light.entity_id
    assert hass.states.get(old_light.entity_id).state == "off"
    assert entities.async_get(old_light.entity_id).device_id == light_device.id
    assert devices.async_get(light_device.id).via_device_id == controller.id
    assert devices.async_get(light_device.id).name_by_user == "Keep me"
    assert devices.async_get(unrelated.id) == unrelated
    await hass.config_entries.async_unload(entry.entry_id)
