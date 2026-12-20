"""Home Assistant's native redacted diagnostics download."""
from .local_status import async_local_status


async def async_get_config_entry_diagnostics(hass, entry) -> dict:
    """Return only allowlisted facts about the current provider connection."""
    return await async_local_status(hass, entry)
