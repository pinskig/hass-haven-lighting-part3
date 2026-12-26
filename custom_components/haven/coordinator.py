"""Poll each Haven location once and share its data with every entity."""

from __future__ import annotations

import asyncio
from contextvars import copy_context
from datetime import datetime, timedelta, timezone
import logging
import time
from typing import Literal

from homeassistant import const as ha_const

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    COMMAND_REFRESH_DELAY, CONF_SOLAR_POLLING, DEFAULT_POLL_INTERVAL, MINIMUM_POLL_RETRY_DELAY,
)
from .havenlighting.devices.location import Location
from .havenlighting.exceptions import (
    ApiError, AuthenticationError, InventoryReadFailed, TransportError,
)
from .havenlighting.models import LightState, TargetKey
from .havenlighting.request_context import get_request_trace, new_request_trace, request_trace
from .havenlighting.version import INTEGRATION_VERSION
from .local_status import diagnostic_error
from .runtime import async_get_account_store
from .solar_polling import solar_poll_interval
from .trace import (
    command_description, sanitize_action_description, state_description, target_reference,
)

_LOGGER = logging.getLogger(__name__)


class HavenCoordinator(DataUpdateCoordinator[dict[TargetKey, LightState]]):
    """Own the scheduled and debounced updates for one location."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, location: Location, account_id: str
    ) -> None:
        self.location = location
        self.account_id = account_id
        self._unloaded = False
        self.last_inventory_success: datetime | None = None
        self.last_diagnostic_error: dict | None = None
        self._refresh_lock = asyncio.Lock()
        self._pending_refresh: Literal["command", "manual"] | None = None
        self._readback_task: asyncio.Task | None = None
        self._refresh_generation = 0
        self._last_refresh_error: BaseException | None = None
        self._last_refresh_data: dict[TargetKey, LightState] = {}
        # Constructed during integration setup: HA binds the current config entry.
        # Omitting the newer config_entry keyword preserves HA 2024.1 support.
        debouncer = Debouncer(hass, _LOGGER, cooldown=COMMAND_REFRESH_DELAY, immediate=False)
        super().__init__(
            hass,
            _LOGGER,
            name="Haven inventory",
            update_interval=DEFAULT_POLL_INTERVAL,
            always_update=False,
            request_refresh_debouncer=debouncer,
        )
        self.config_entry = entry
        if entry.pref_disable_polling:
            # Keep HA's version-specific locking and distinguish the actual
            # readback from a direct refresh while its timer is pending.
            refresh = debouncer.function
            assert refresh is not None

            async def debounced_refresh() -> None:
                if self._pending_refresh == "command":
                    self._readback_task = asyncio.current_task()
                self._pending_refresh = None
                try:
                    await refresh()
                finally:
                    self._readback_task = None

            debouncer.function = debounced_refresh

    async def async_shutdown(self) -> None:
        """Prevent a late command acknowledgement from restarting polling."""
        self._unloaded = True
        await super().async_shutdown()

    async def async_request_refresh(self, *, command_readback: bool = False) -> None:
        """A manual entity update takes precedence over a pending readback."""
        if self.config_entry.pref_disable_polling:
            # A manual request must remain manual across later commands. Older
            # HA merges a request arriving while the debouncer is running.
            if not command_readback and self._readback_task is not None:
                self._readback_task = None
            elif not command_readback:
                self._pending_refresh = "manual"
            elif self._pending_refresh is None:
                self._pending_refresh = "command"
        await super().async_request_refresh()

    async def _async_update_data(self) -> dict[TargetKey, LightState]:
        # Also serialize explicit refreshes on older HA coordinator versions.
        # A direct refresh cancels any pending timer or joins an active read.
        if self._readback_task is not asyncio.current_task():
            self._pending_refresh = None
            self._readback_task = None
        generation = self._refresh_generation
        async with self._refresh_lock:
            if generation != self._refresh_generation:
                if self._last_refresh_error is not None:
                    raise self._last_refresh_error
                return self._last_refresh_data
            try:
                data = await self._async_fetch_data()
                self._last_refresh_data = data
                self._last_refresh_error = None
                return data
            except (Exception, asyncio.CancelledError) as error:
                self._last_refresh_error = error
                raise
            finally:
                self._refresh_generation += 1

    async def _async_fetch_data(self) -> dict[TargetKey, LightState]:
        trace_id = new_request_trace()
        previous = self.data or {}
        started = time.monotonic()
        _LOGGER.debug("Haven poll: phase=started trace=%s", trace_id)
        try:
            with request_trace(trace_id):
                data = await self.hass.async_add_executor_job(
                    copy_context().run, self.location.refresh_and_snapshot, True
                )
        except AuthenticationError as error:
            self.last_diagnostic_error = diagnostic_error(error, "inventory")
            _LOGGER.debug("Haven poll: phase=failed trace=%s category=authentication", trace_id)
            raise ConfigEntryAuthFailed(
                "Haven authentication expired; check the integration credentials"
            ) from error
        except ApiError as error:
            if error.rate_limited_locally:
                # An earlier command may already have scheduled this read.
                # Without periodic polling HA cannot recover an unavailable
                # entity. Retain healthy data and its original read timestamp.
                if (
                    self.config_entry.pref_disable_polling
                    and self.last_update_success
                    and self.data is not None
                ):
                    _LOGGER.debug("Haven poll: phase=skipped trace=%s local_cooldown=True", trace_id)
                    return self.data
            else:
                self.last_diagnostic_error = diagnostic_error(error, "inventory")
            _LOGGER.debug(
                "Haven poll: phase=failed trace=%s category=api status=%s local_cooldown=%s",
                trace_id, error.code, error.rate_limited_locally,
            )
            accounts = await async_get_account_store(self.hass)
            await accounts.async_flush()
            if (
                self._readback_task is asyncio.current_task()
                and isinstance(error, TransportError)
                and self.config_entry.pref_disable_polling
                and self.last_update_success
                and self.data is not None
            ):
                # No automatic poll can restore availability. Keep the last
                # acknowledgment and its original inventory timestamp.
                return self.data
            delay = max(MINIMUM_POLL_RETRY_DELAY, error.retry_after or 0)
            if isinstance(error, InventoryReadFailed):
                delay = max(delay, int(DEFAULT_POLL_INTERVAL.total_seconds()))
            self.update_interval = timedelta(seconds=delay)
            failure = UpdateFailed(str(error))
            # Current HA honors this for scheduled retries. The request gate
            # enforces cooldowns during setup and on older HA versions too.
            failure.retry_after = delay
            raise failure from error
        except Exception as error:
            self.last_diagnostic_error = diagnostic_error(error, "inventory")
            raise

        now = datetime.now(timezone.utc)
        self.last_inventory_success = now
        self.update_interval = (
            solar_poll_interval(self.hass, now)
            if self.config_entry.options.get(CONF_SOLAR_POLLING) is True
            else DEFAULT_POLL_INTERVAL
        )
        if _LOGGER.isEnabledFor(logging.DEBUG):
            for key in previous.keys() | data.keys():
                _LOGGER.debug(
                    "Haven poll state: trace=%s target=%s before=%s reported=%s",
                    trace_id, target_reference(self.account_id, key),
                    state_description(previous.get(key)), state_description(data.get(key)),
                )
            _LOGGER.debug(
                "Haven poll: phase=completed trace=%s elapsed=%.3fs targets=%s source=inventory",
                trace_id, time.monotonic() - started, len(data),
            )
        return data

    async def async_send_commands(
        self, key: TargetKey, commands: list[tuple[str, tuple]], *,
        requested: dict | None = None,
    ) -> None:
        """Publish acknowledged command state and schedule one shared refresh."""
        trace_id = get_request_trace()
        if trace_id == "-":
            trace_id = new_request_trace()
        received_at = time.monotonic()
        if _LOGGER.isEnabledFor(logging.DEBUG):
            _LOGGER.debug(
                "Haven action: phase=received trace=%s target=%s requested=%s mapped=%s "
                "ha=%s version=%s",
                trace_id, target_reference(self.account_id, key),
                sanitize_action_description(requested), command_description(commands),
                getattr(ha_const, "__version__", "unknown"), INTEGRATION_VERSION,
            )
        with request_trace(trace_id):
            async with self._refresh_lock:
                if self._unloaded:
                    raise HomeAssistantError("Haven integration is unloaded")
                before = (self.data or {}).get(key)
                started = time.monotonic()
                _LOGGER.debug(
                    "Haven action: phase=started trace=%s queue_wait=%.3fs",
                    trace_id, started - received_at,
                )
                # Waiting for the lock is cancellable. Once submitted, a worker
                # can still change the lights. Keep HA's service ordering until
                # we have handled its result, even on repeated cancellation.
                cancelled = None
                worker = asyncio.ensure_future(
                    self.hass.async_add_executor_job(
                        copy_context().run, self.location.execute_commands, key, commands
                    )
                )
                while not worker.done():
                    try:
                        # Cancelling wait() leaves the executor future intact.
                        await asyncio.wait((worker,))
                    except asyncio.CancelledError as exc:
                        cancelled = exc
                try:
                    data = worker.result()
                except (ApiError, AuthenticationError) as error:
                    local_cooldown = isinstance(error, ApiError) and error.rate_limited_locally
                    if not local_cooldown:
                        self.last_diagnostic_error = diagnostic_error(error, "command")
                    # Acknowledgments permit optimistic state, not confirmation
                    # of physical device state. Keep accepted partial changes.
                    data = self.location.snapshot
                    self._last_refresh_data = data
                    # Do not cancel reconciliation or postpone the normal poll
                    # when a failed batch has changed only part of the state.
                    if not self._unloaded and self.last_update_success and data != self.data:
                        self.data = data
                        self.async_update_listeners()
                    if _LOGGER.isEnabledFor(logging.DEBUG):
                        _LOGGER.debug(
                            "Haven action: phase=error trace=%s target=%s status=%s "
                            "local_cooldown=%s elapsed=%.3fs before=%s after=%s source=optimistic",
                            trace_id, target_reference(self.account_id, key), error.code,
                            local_cooldown,
                            time.monotonic() - started,
                            state_description(before), state_description(data.get(key)),
                        )
                    accounts = await async_get_account_store(self.hass)
                    await accounts.async_flush()
                    if not self._unloaded:
                        if isinstance(error, AuthenticationError):
                            self.config_entry.async_start_reauth(self.hass)
                        elif (
                            error.code == 429
                            and not local_cooldown
                            and not self.config_entry.pref_disable_polling
                        ):
                            # Queue only a read. The gate suppresses HTTP until
                            # the cooldown ends. Don't await it under the lock.
                            self.hass.async_create_task(self.async_request_refresh())
                    if cancelled is not None:
                        raise cancelled from None
                    raise HomeAssistantError(str(error)) from error
                self._last_refresh_data = data
                if not self._unloaded:
                    self.async_set_updated_data(data)
                if _LOGGER.isEnabledFor(logging.DEBUG):
                    _LOGGER.debug(
                        "Haven action: phase=accepted trace=%s target=%s elapsed=%.3fs "
                        "before=%s after=%s source=optimistic",
                        trace_id, target_reference(self.account_id, key),
                        time.monotonic() - started,
                        state_description(before), state_description(data.get(key)),
                    )
            if not self._unloaded:
                await self.async_request_refresh(command_readback=True)
            if cancelled is not None:
                raise cancelled
