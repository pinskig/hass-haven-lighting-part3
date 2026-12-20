"""Local Haven cooldown indicator."""
from datetime import timedelta

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.helpers.entity import EntityCategory

from .local_status import async_local_status

# This platform polls local diagnostic state only. It never refreshes inventory.
SCAN_INTERVAL = timedelta(seconds=30)


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    """Expose one cooldown indicator per loaded account config entry."""
    async_add_entities([HavenCooldown(entry)], True)


class HavenCooldown(BinarySensorEntity):
    """Whether the shared local gate is preventing provider requests."""

    _attr_name = "Haven cooldown"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:timer-sand"

    def __init__(self, entry) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_cooldown"

    async def async_update(self) -> None:
        """Refresh without any provider request or coordinator listener."""
        status = await async_local_status(self.hass, self._entry)
        self._attr_is_on = status.pop("in_cooldown")
        self._attr_extra_state_attributes = status
