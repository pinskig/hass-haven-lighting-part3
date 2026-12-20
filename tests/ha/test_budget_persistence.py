"""Count submissions to Home Assistant's Store for account budget changes."""

import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from conftest import async_drain_scheduled_work


def single_budget(call):
    """Extract the only account from one Store.async_save call."""
    (budget,) = call.args[0]["accounts"].values()
    return budget


async def test_only_changed_budgets_trigger_saves(hass):
    from custom_components.haven.havenlighting.exceptions import ApiError
    from custom_components.haven.runtime import async_get_account_store

    accounts = await async_get_account_store(hass)
    gate = await accounts.async_get_gate("account@example.invalid")
    with patch.object(accounts._store, "async_save", wraps=accounts._store.async_save) as save:
        for _ in range(3):
            gate.record_error()
            await accounts.async_flush()
        save.assert_not_awaited()

        gate.record_rate_limit(900)
        await accounts.async_flush()
        save.assert_awaited_once()
        for _ in range(3):
            with pytest.raises(ApiError) as blocked:
                gate.raise_if_blocked()
            assert blocked.value.rate_limited_locally
            await accounts.async_flush()
        save.assert_awaited_once()

        gate.record_rate_limit(1800)
        await asyncio.gather(accounts.async_flush(), accounts.async_flush())
        assert save.await_count == 2
        first, second = map(single_budget, save.await_args_list)
        assert second["retry_at"] > first["retry_at"]


async def test_delayed_save_and_explicit_flush_share_progress(hass):
    from custom_components.haven.runtime import async_get_account_store

    accounts = await async_get_account_store(hass)
    gate = await accounts.async_get_gate("account@example.invalid")
    with patch.object(accounts._store, "async_save", wraps=accounts._store.async_save) as save:
        gate.record_rate_limit(900)
        await accounts.async_flush()
        for _ in range(gate.STABLE_SUCCESS_THRESHOLD):
            gate.record_success()
        await asyncio.sleep(0)
        save.assert_awaited_once()
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
        await async_drain_scheduled_work(hass)
        assert save.await_count == 2
        assert single_budget(save.await_args)["consecutive_429"] == 0
        await accounts.async_flush()
        assert save.await_count == 2


async def test_snapshot_arriving_during_save_remains_pending(hass):
    from custom_components.haven.runtime import account_key, async_get_account_store

    accounts = await async_get_account_store(hass)
    first = await accounts.async_get_gate("first@example.invalid")
    second = await accounts.async_get_gate("second@example.invalid")
    original_save = accounts._store.async_save

    async def save_with_update(data):
        if len(data["accounts"]) == 1:
            second.record_service_unavailable(1200)
            await asyncio.sleep(0)  # Deliver the second gate's callback before returning.
        await original_save(data)

    with patch.object(accounts._store, "async_save", side_effect=save_with_update) as save:
        first.record_rate_limit(900)
        await accounts.async_flush()
        await accounts.async_flush()
        await accounts.async_flush()
        assert save.await_count == 2
        budgets = save.await_args.args[0]["accounts"]
        assert budgets[account_key("first@example.invalid")]["status"] == 429
        assert budgets[account_key("second@example.invalid")]["status"] == 503


async def test_interrupted_save_can_be_flushed_again(hass):
    from custom_components.haven.runtime import async_get_account_store

    accounts = await async_get_account_store(hass)
    gate = await accounts.async_get_gate("account@example.invalid")
    gate.record_rate_limit(900)
    with patch.object(accounts._store, "async_save", side_effect=[asyncio.CancelledError, None]) as save:
        with pytest.raises(asyncio.CancelledError):
            await accounts.async_flush()
        await accounts.async_flush()
        assert save.await_count == 2
        assert save.await_args_list[0] == save.await_args_list[1]
