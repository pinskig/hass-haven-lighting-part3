"""Optional local-time scheduling; no provider requests or Sun entity needed."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from .const import DEFAULT_POLL_INTERVAL

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

DAYLIGHT_POLL_INTERVAL = timedelta(minutes=15)
SOLAR_BUFFER = timedelta(minutes=30)


def solar_poll_interval(hass: HomeAssistant, now: datetime) -> timedelta:
    """Return the next healthy polling interval from HA's own solar events."""
    # Lazy import keeps the default path independent of solar helpers. Home
    # Assistant exposes the same date-based API at the supported endpoints.
    from homeassistant.helpers.sun import get_astral_event_date

    try:
        if now.utcoffset() is None:
            return DEFAULT_POLL_INTERVAL
        date = now.astimezone(ZoneInfo(hass.config.time_zone)).date()
        sunrise = get_astral_event_date(hass, "sunrise", date)
        sunset = get_astral_event_date(hass, "sunset", date)
        if sunrise is None or sunset is None:
            return DEFAULT_POLL_INTERVAL
        day_start, day_end = sunrise + SOLAR_BUFFER, sunset - SOLAR_BUFFER
        if not day_start <= now < day_end:
            return DEFAULT_POLL_INTERVAL
        # Aim for the start of the evening buffer instead of sleeping through
        # it, but never poll sooner solely because of a solar transition.
        return max(DEFAULT_POLL_INTERVAL, min(DAYLIGHT_POLL_INTERVAL, day_end - now))
    except (TypeError, ValueError, OverflowError, KeyError, OSError):
        # Invalid timezone, position, solar data or clock: use normal cadence.
        return DEFAULT_POLL_INTERVAL
