"""Shared Haven integration settings."""

from datetime import timedelta

DOMAIN = "haven"
# Healthy background reads and error recovery deliberately run at different rates.
CONF_SOLAR_POLLING = "solar_polling"
DEFAULT_POLL_INTERVAL = timedelta(minutes=5)
MINIMUM_POLL_RETRY_DELAY = 60
COMMAND_REFRESH_DELAY = 5.0
