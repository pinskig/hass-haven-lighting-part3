"""Migrate legacy registry identities without deleting users' entries."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import DOMAIN
from .coordinator import HavenCoordinator
from .havenlighting.models import LightState, TargetKey

_LOGGER = logging.getLogger(__name__)
_LEGACY_PREFIX = "haven_light_"
WHITE_TEMPERATURE_SUFFIX = "white_temperature"
COLOR_PRESET_SUFFIX = "color_preset"


def entity_unique_id(account_id: str, key: TargetKey) -> str:
    return f"haven:{account_id}:{key.location_id}:{key.kind.lower()}:{key.remote_id}"


def location_identifier(account_id: str, location_id: int) -> str:
    return f"haven:{account_id}:location:{location_id}"


def _haven_identifiers(device) -> Iterator[str]:
    """Read exact Haven pairs; HA or other integrations can store composite IDs."""
    for identifier in device.identifiers:
        if (
            isinstance(identifier, tuple)
            and len(identifier) == 2
            and identifier[0] == DOMAIN
            and isinstance(identifier[1], str)
        ):
            yield identifier[1]


def _exclusively_owned(device, entry_id: str) -> bool:
    # HA 2026.10 has single-owner devices; older releases use a set.
    if hasattr(device, "config_entry_id"):
        return device.config_entry_id == entry_id
    return device.config_entries == {entry_id}


def _matches_controller(device, entry_id: str, account_id: str, location_id: int) -> bool:
    """Use a controller as migration evidence only when all its Haven IDs agree."""
    if device.model != "Haven Controller/Location" or not _exclusively_owned(device, entry_id):
        return False
    identifiers = set(_haven_identifiers(device))
    return bool(identifiers) and identifiers <= {
        str(location_id), location_identifier(account_id, location_id)
    }


def _foreign_entity(entities: er.EntityRegistry, entry_id: str, unique_id: str) -> str | None:
    """Check every entity that will be registered, including detached selectors."""
    for domain, uid in (
        ("light", unique_id),
        ("select", f"{unique_id}:{WHITE_TEMPERATURE_SUFFIX}"),
        ("select", f"{unique_id}:{COLOR_PRESET_SUFFIX}"),
    ):
        entity_id = entities.async_get_entity_id(domain, DOMAIN, uid)
        if entity_id and entities.async_get(entity_id).config_entry_id not in (None, entry_id):
            return entity_id
    return None


@callback
def async_watch_inventory(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: HavenCoordinator,
    add_targets: Callable[[list[TargetKey]], None],
) -> None:
    """Subscribe a platform to safe inventory additions for this coordinator."""
    runtime = hass.data[DOMAIN][entry.entry_id]
    warned = runtime.setdefault("registry_warnings", set())
    # Entry setup prepared the initial targets before forwarding either platform.
    # Share the same safe set and conflict listeners across lights and selectors.
    watchers = runtime["inventory_watchers"]
    if coordinator in watchers:
        watchers[coordinator](add_targets)
        return
    known = set(coordinator.data or {})
    subscribers: list[Callable[[list[TargetKey]], None]] = []
    deferred: list[tuple[Callable[[list[TargetKey]], None], set[TargetKey]]] = []
    blocked: dict[TargetKey, str] = {}
    listening = False

    def ordered(keys: set[TargetKey]) -> list[TargetKey]:
        return sorted(keys, key=lambda key: (key.kind, key.remote_id))

    @callback
    def subscribe(add: Callable[[list[TargetKey]], None]) -> None:
        subscribers.append(add)
        initial = known.intersection(coordinator.data or {})
        if missing := known - initial:
            deferred.append((add, missing))
        if initial:
            add(ordered(initial))

    @callback
    def registry_changed(event) -> None:
        # Equal polls suppress coordinator notifications. A registry edit can
        # therefore be the only signal that the owner released this target.
        data = event.data
        if blocked and any(
            data.get(field) in blocked.values()
            for field in ("device_id", "entity_id", "old_entity_id")
        ):
            blocked.clear()
            add_new_entities()

    @callback
    def add_new_entities() -> None:
        nonlocal listening
        if not coordinator.last_update_success:
            return
        # A later subscriber can miss approved targets while they are absent.
        for add, missing in deferred:
            if returned := missing.intersection(coordinator.data or {}):
                add(ordered(returned))
                missing.difference_update(returned)
        added = (coordinator.data or {}).keys() - known - blocked.keys()
        if not added:
            return
        conflicts = async_prepare_registries(
            hass, entry, [coordinator], warned, new_targets=added
        )
        if conflicts:
            blocked.update(conflicts)
            if not listening:
                for event in (dr.EVENT_DEVICE_REGISTRY_UPDATED, er.EVENT_ENTITY_REGISTRY_UPDATED):
                    entry.async_on_unload(hass.bus.async_listen(event, registry_changed))
                listening = True
            added.difference_update(conflicts)
        if added:
            known.update(added)
            keys = ordered(added)
            for add in subscribers:
                add(keys)

    watchers[coordinator] = subscribe
    entry.async_on_unload(coordinator.async_add_listener(add_new_entities))
    subscribe(add_targets)


@callback
def async_sync_device_name(hass: HomeAssistant, registry_entry, name: str) -> None:
    """The light and both selectors share one device, even if one is disabled."""
    if registry_entry is None or not registry_entry.device_id:
        return
    registry = dr.async_get(hass)
    device = registry.async_get(registry_entry.device_id)
    if device is not None and device.name != name:
        registry.async_update_device(device.id, name=name)


@callback
def async_prepare_registries(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinators: list[HavenCoordinator],
    warned: set[str],
    *,
    new_targets: set[TargetKey] | None = None,
) -> dict[TargetKey, str]:
    """Preserve registry IDs and customization where legacy identity is known.

    Missing targets stay in the registry. Ambiguous legacy identities stay
    unavailable instead of being silently redirected to a different target.
    Setup fails before any mutation. At runtime, return the conflicting
    registry IDs and prepare only the safe additions.
    """
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    registered = dr.async_entries_for_config_entry(devices, entry.entry_id)
    by_identifier = {
        (DOMAIN, identifier): device
        for device in registered
        for identifier in _haven_identifiers(device)
    }
    # Older HA registries match identifiers globally. Do not let get_or_create
    # attach this entry to, or change, another entry's namespaced device.
    all_devices = devices.devices
    # Older HA exposes a mapping; current HA iterates device entries directly.
    if isinstance(all_devices, Mapping):
        all_devices = all_devices.values()
    foreign_devices = {
        identifier: device.id
        for device in all_devices
        if not _exclusively_owned(device, entry.entry_id)
        for identifier in _haven_identifiers(device)
    }
    conflicts: dict[TargetKey, str] = {}
    for coordinator in coordinators:
        parent_conflict = foreign_devices.get(
            location_identifier(coordinator.account_id, coordinator.location.location_id)
        )
        if parent_conflict and new_targets is None:
            raise ConfigEntryError(
                "Another entry already owns this Haven controller; resolve the duplicate account entry"
            )
        for key in (coordinator.data or {}):
            if new_targets is not None and key not in new_targets:
                continue
            unique_id = entity_unique_id(coordinator.account_id, key)
            conflict = (
                parent_conflict or foreign_devices.get(unique_id)
                or _foreign_entity(entities, entry.entry_id, unique_id)
            )
            if not conflict:
                continue
            if new_targets is None:
                raise ConfigEntryError(
                    "Another entry already owns this Haven target; resolve the duplicate account entry"
                )
            conflicts[key] = conflict
            if conflict not in warned:
                _LOGGER.warning(
                    "Skipping Haven discovery for a target owned by another entry (%s). "
                    "Resolve the registry conflict to enable discovery", conflict,
                )
                warned.add(conflict)

    if new_targets is not None and not new_targets.difference(conflicts):
        return conflicts
    parents: dict[int, str] = {}
    parent_locations: dict[str, int] = {}
    targets: dict[TargetKey, tuple[HavenCoordinator, LightState]] = {}
    by_remote_id: dict[int, list[TargetKey]] = defaultdict(list)

    for coordinator in coordinators:
        location = coordinator.location
        identifier = (DOMAIN, location_identifier(coordinator.account_id, location.location_id))
        parent = by_identifier.get(identifier)
        legacy = by_identifier.get((DOMAIN, str(location.location_id)))
        if legacy is not None and not _matches_controller(
            legacy, entry.entry_id, coordinator.account_id, location.location_id
        ):
            legacy = None
        if parent is None and legacy is not None:
            parent = devices.async_update_device(
                legacy.id,
                new_identifiers=(legacy.identifiers - {(DOMAIN, str(location.location_id))})
                | {identifier},
            )
        if parent is None:
            parent = devices.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={identifier},
                manufacturer="Haven",
                name=location.name,
                model="Haven Controller/Location",
            )
        parents[location.location_id] = parent.id
        if _matches_controller(parent, entry.entry_id, coordinator.account_id, location.location_id):
            parent_locations[parent.id] = location.location_id
        if legacy is not None:
            parent_locations[legacy.id] = location.location_id
        for key, state in (coordinator.data or {}).items():
            if new_targets is not None and (key not in new_targets or key in conflicts):
                continue
            targets[key] = (coordinator, state)
            by_remote_id[key.remote_id].append(key)

    # Plan entity migrations before claiming devices, using both the recorded
    # kind and parent when a raw number appears in more than one namespace.
    migrations = {}
    for entity in er.async_entries_for_config_entry(entities, entry.entry_id):
        if entity.domain != "light" or not entity.unique_id.startswith(_LEGACY_PREFIX):
            continue
        raw_id = entity.unique_id[len(_LEGACY_PREFIX):]
        if not raw_id.isascii() or not raw_id.isdecimal():
            continue
        candidates = list(by_remote_id.get(int(raw_id), []))
        if not candidates:
            continue
        legacy_device = devices.async_get(entity.device_id) if entity.device_id else None
        kinds = {"Haven Zone": "Zone", "Haven Group": "Group"}
        kind = kinds.get(legacy_device.model) if legacy_device else None
        # An absent or conflicting controller cannot establish identity.
        location_id = None
        if legacy_device is not None and legacy_device.via_device_id:
            location_id = parent_locations.get(legacy_device.via_device_id)
        if kind is None or location_id is None or not _exclusively_owned(legacy_device, entry.entry_id):
            if entity.entity_id not in warned:
                _LOGGER.warning(
                    "Cannot safely migrate %s: its legacy kind, parent, or ownership is unknown. "
                    "The old entity is retained; use the separately discovered target",
                    entity.entity_id,
                )
                warned.add(entity.entity_id)
            continue
        candidates = [
            key for key in candidates if key.kind == kind and key.location_id == location_id
        ]
        if len(candidates) != 1:
            if len(candidates) > 1 and entity.entity_id not in warned:
                _LOGGER.warning(
                    "Cannot safely migrate %s: several Haven targets share its legacy ID. "
                    "The old entity is retained; use the separate newly discovered targets",
                    entity.entity_id,
                )
                warned.add(entity.entity_id)
            continue
        key = candidates[0]
        coordinator, _state = targets[key]
        unique_id = entity_unique_id(coordinator.account_id, key)
        if not legacy_device.identifiers & {
            (DOMAIN, str(key.remote_id)), (DOMAIN, unique_id)
        }:
            if entity.entity_id not in warned:
                _LOGGER.warning(
                    "Retaining legacy %s because its device identifier does not match the target; "
                    "automatic migration would change device automation references",
                    entity.entity_id,
                )
                warned.add(entity.entity_id)
            continue
        existing_device = by_identifier.get((DOMAIN, unique_id))
        if existing_device is not None and existing_device.id != legacy_device.id:
            if entity.entity_id not in warned:
                _LOGGER.warning(
                    "Retaining legacy %s because its Haven target already has a different device entry; "
                    "automatic migration would change device automation references",
                    entity.entity_id,
                )
                warned.add(entity.entity_id)
            continue
        existing_id = entities.async_get_entity_id("light", DOMAIN, unique_id)
        if existing_id is not None and existing_id != entity.entity_id:
            if entity.entity_id not in warned:
                _LOGGER.warning(
                    "Retaining legacy %s because %s already owns its Haven target",
                    entity.entity_id, existing_id,
                )
                warned.add(entity.entity_id)
            continue
        migrations[key] = (entity, legacy_device)

    claimed_devices = set(parents.values())
    for key, (coordinator, state) in targets.items():
        unique_id = entity_unique_id(coordinator.account_id, key)
        identifier = (DOMAIN, unique_id)
        device = by_identifier.get(identifier)
        migration = migrations.get(key)
        legacy = migration[1] if migration else None
        if (
            device is None
            and legacy is not None
            and legacy.id not in claimed_devices
            and (DOMAIN, str(key.remote_id)) in legacy.identifiers
            and _exclusively_owned(legacy, entry.entry_id)
        ):
            device = devices.async_update_device(
                legacy.id,
                new_identifiers=(legacy.identifiers - {(DOMAIN, str(key.remote_id))})
                | {identifier},
                via_device_id=parents[key.location_id],
            )
        if device is None:
            device = devices.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={identifier},
                manufacturer="Haven",
                model=f"Haven {key.kind}",
                name=state.name,
            )
        claimed_devices.add(device.id)
        # Both minimum and current HA support via_device_id on updates. This
        # avoids the old identifier-only via_device lookup across accounts.
        devices.async_update_device(device.id, via_device_id=parents[key.location_id])
        if migration is not None:
            entity, _legacy = migration
            entities.async_update_entity(
                entity.entity_id, new_unique_id=unique_id, device_id=device.id
            )
    return conflicts
