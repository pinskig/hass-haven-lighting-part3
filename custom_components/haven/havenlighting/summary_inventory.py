"""Decode the provider's combined inventory without changing target identities."""

from typing import Any

from .exceptions import ApiError
from .models import LightState, TargetKey
from .parsing import parse_integer, parse_name, parse_target_state

SUMMARY_ENDPOINT = "/Location/InformationSummaryWithAllZonesGroup"


class SummaryLocationMismatch(ApiError):
    """A valid but wrong location identifier is not a compatibility failure."""


def parse_inventory_summary(
    response: Any, location_id: int
) -> tuple[dict[TargetKey, LightState], str | None]:
    """Accept only the known typed collections and understood state scale."""
    if not isinstance(response, dict):
        raise ApiError("Haven summary must be an object")
    if parse_integer(response.get("locationId"), "locationId", minimum=1) != location_id:
        raise SummaryLocationMismatch("Haven summary belongs to another location")
    zones, groups = response.get("zones"), response.get("groups")
    if not isinstance(zones, list) or not isinstance(groups, list):
        raise ApiError("Haven summary must contain both typed collections")
    if not zones and not groups:
        # This endpoint can have standalone lights or omit compatible targets.
        # Let the legacy endpoints confirm an empty published inventory.
        raise ApiError("Haven summary contains no compatible targets to verify")
    location_name = response.get("name")
    if location_name is not None:
        location_name = parse_name(location_name, "location name")

    states: dict[TargetKey, LightState] = {}

    def add(state: LightState) -> None:
        if state.key in states:
            raise ApiError("Haven summary contains a duplicate target")
        states[state.key] = state

    for row in zones:
        if not isinstance(row, dict) or "lightBrightnessId" not in row:
            raise ApiError("Haven summary zone lacks its expected brightness field")
        status = row.get("status")
        if status not in ("ON", "OFF"):
            raise ApiError("Haven summary zone has an unknown power state")
        # The text status is the inventory-reported state for a zone; the
        # numeric status and connection fields do not confirm physical output.
        add(parse_target_state(
            location_id, "Zone", {**row, "isOn": status == "ON"},
            id_field="zoneId", brightness_fields=("lightBrightnessId",),
        ))

    for row in groups:
        if not isinstance(row, dict) or "brightnessId" not in row:
            raise ApiError("Haven summary group lacks its expected brightness field")
        # -1 is observed for a group with no concrete color. Do not convert
        # it to an existing preset ID or expand nested lights into HA targets.
        group = row if type(row.get("colorId")) is not int or row["colorId"] != -1 else {
            **row, "colorId": None
        }
        add(parse_target_state(
            location_id, "Group", group, id_field="groupId", name_field="groupName",
            brightness_fields=("brightnessId",),
        ))

    return states, location_name
