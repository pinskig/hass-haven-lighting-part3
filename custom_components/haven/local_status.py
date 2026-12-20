"""A redacted view of local Haven state, independent of provider polling."""
from __future__ import annotations

from datetime import datetime, timezone
from math import ceil

from .const import DOMAIN
from .havenlighting.exceptions import ApiError, AuthenticationError
from .havenlighting.version import INTEGRATION_VERSION
from .runtime import async_get_account_store


def diagnostic_error(error: Exception, source: str) -> dict:
    """Record only fixed labels, not exception text, payloads, or identifiers."""
    if isinstance(error, AuthenticationError):
        category = "authentication"
    elif isinstance(error, ApiError):
        category = {
            409: "conflict",
            429: "rate_limited",
            503: "service_unavailable",
        }.get(error.code, "transport_error" if error.code is None else "api_error")
    else:
        category = "unexpected_error"
    return {"category": category, "source": source, "at": datetime.now(timezone.utc)}


async def async_local_status(hass, entry) -> dict:
    """Read only stored and in-memory status; never call or schedule Haven."""
    runtime = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    coordinators = runtime.get("coordinators", ())
    successes = [c.last_inventory_success for c in coordinators if c.last_inventory_success]
    errors = [c.last_diagnostic_error for c in coordinators if c.last_diagnostic_error]
    if error := runtime.get("setup_diagnostic_error"):
        errors.append(error)
    latest = max(errors, key=lambda item: item["at"], default=None)
    accounts = await async_get_account_store(hass)
    gate = await accounts.async_get_gate(entry.data["email"])
    # snapshot() takes the transport lock. Never wait for that lock on HA's
    # event loop or hold it while serializing the diagnostic result.
    budget = await hass.async_add_executor_job(gate.snapshot)
    retry_at = budget["retry_at"]
    return {
        "integration_version": INTEGRATION_VERSION,
        "in_cooldown": retry_at is not None,
        "cooldown_http_status": budget["status"],
        "next_eligible_provider_request": (
            datetime.fromtimestamp(ceil(retry_at), timezone.utc).isoformat()
            if retry_at is not None else None
        ),
        "last_successful_inventory_read": max(successes).isoformat() if successes else None,
        "last_error": (
            {"category": latest["category"], "source": latest["source"],
             "at": latest["at"].isoformat()} if latest else None
        ),
    }
