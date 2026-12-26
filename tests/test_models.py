"""Offline identity, validation, immutable-state, and publication regressions."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "haven"))

from havenlighting.devices.light import Light
from havenlighting.devices.location import Location
from havenlighting.exceptions import ApiError
from havenlighting.models import LightState, TargetKey


def zone(remote_id=101, **changes):
    return {"id": remote_id, "name": "Test zone", "isZone": True, "isOn": True,
            "lightBrightnessId": 5, "colorId": 11, **changes}


def group(remote_id=202, **changes):
    return {"groupId": remote_id, "groupName": "Test group", "isOn": True,
            "brightnessId": 5, "colorId": 11, **changes}


class FakeApi:
    """Endpoint fixture with no network implementation or real credentials."""

    def __init__(self):
        self.zones = [zone()]
        self.groups = [group()]
        self.user = {"defaultLocationId": 123456}
        self.calls = []
        self.command_error = None
        self.on_command = lambda _path, _kwargs: None
        self.on_zone = lambda: None
        self.on_group = lambda: None

    def make_request(self, method, path, **kwargs):
        self.calls.append((method, path, deepcopy(kwargs)))
        if method == "POST":
            self.on_command(path, kwargs)
            if self.command_error:
                raise self.command_error
            return {}
        if "OrderedList" in path:
            self.on_zone()
            result = self.zones
        elif "AllGroupsByLocation" in path:
            self.on_group()
            result = self.groups
        elif "GetUserInfo" in path:
            result = self.user
        else:
            raise AssertionError(f"Unexpected offline request {method} {path}")
        if isinstance(result, Exception):
            raise result
        return deepcopy(result)


class ObservedLock:
    """Coordinate a poll and queued command without timing-based sleeps."""

    def __init__(self, notify_at, *, reentrant=False):
        self._lock = threading.RLock() if reentrant else threading.Lock()
        self._counter_lock = threading.Lock()
        self._attempts = 0
        self.notify_at = notify_at
        self.entered = threading.Event()

    def __enter__(self):
        with self._counter_lock:
            self._attempts += 1
            if self._attempts == self.notify_at:
                self.entered.set()
        self._lock.acquire()

    def __exit__(self, *args):
        self._lock.release()


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.location = Location(self.api, 123456)
        self.location._summary_eligible = False
        self.zone_key = TargetKey(123456, "Zone", 101)
        self.group_key = TargetKey(123456, "Group", 202)

    def test_optional_pattern_rate_tracks_valid_reported_inventory_only(self):
        self.api.zones = [zone(colorId=35, patternSpeed=120)]
        self.api.groups = [group(colorId=33, patternSpeed="68")]
        self.location.refresh_devices(True)
        self.assertEqual(self.location.snapshot[self.zone_key].reported_pattern_rate, 120)
        self.assertEqual(self.location.snapshot[self.group_key].reported_pattern_rate, 68)
        for invalid in (None, 0, -1, True, 60.5, {"value": 60}, "1 min"):
            with self.subTest(invalid=invalid):
                self.api.zones = [zone(colorId=35, patternSpeed=invalid)]
                self.location.refresh_devices(True)
                self.assertIsNone(self.location.snapshot[self.zone_key].reported_pattern_rate)
                self.assertEqual(self.location.snapshot[self.group_key].reported_pattern_rate, 68)
        for other in (zone(colorId=11, patternSpeed=120),
                      zone(isOn=False, colorId=35, patternSpeed=120)):
            self.api.zones = [other]
            self.location.refresh_devices(True)
            self.assertIsNone(self.location.snapshot[self.zone_key].reported_pattern_rate)

    def test_reported_holiday_patterns_accept_positive_rates_but_not_zero(self):
        from havenlighting.colors import HAVEN_COLOR_MAP, PATTERN_BY_ID

        for color, name, reported, expected in (
            (36, "Christmas", 63, 63), (37, "July 4th", 120, 120), (38, "Halloween", 0, None),
        ):
            with self.subTest(pattern=name):
                self.api.zones = [zone(colorId=color, patternSpeed=reported)]
                self.location.refresh_devices(True)
                self.assertEqual(PATTERN_BY_ID[color], name)
                self.assertNotIn(name, HAVEN_COLOR_MAP)
                self.assertEqual(self.location.snapshot[self.zone_key].reported_pattern_rate, expected)
        self.assertFalse(any(method == "POST" for method, _, _ in self.api.calls))

    def test_zone_and_group_with_the_same_number_remain_independent(self):
        self.api.groups = [group(101)]
        self.location.refresh_devices(True)
        zone_target = self.location.lights[self.zone_key]
        group_key = TargetKey(123456, "Group", 101)
        group_target = self.location.lights[group_key]
        self.assertEqual(set(self.location.snapshot), {self.zone_key, group_key})
        self.assertIsNot(zone_target, group_target)
        zone_target.turn_off()
        group_target.turn_on()
        sent = [kwargs["json"] for method, _, kwargs in self.api.calls if method == "POST"]
        self.assertEqual(sent, [{"id": 101, "type": "Zone"}, {"id": 101, "type": "Group"}])
        self.assertFalse(zone_target.is_on)
        self.assertTrue(group_target.is_on)

    def test_payload_type_cannot_change_endpoint_identity(self):
        self.api.zones = [zone(type="Group")]
        self.api.groups = [group(type="Zone")]
        self.location.refresh_devices(True)
        self.assertEqual(self.location.lights[self.zone_key].kind, "Zone")
        self.assertEqual(self.location.lights[self.group_key].kind, "Group")
        target = self.location.lights[self.zone_key]
        with self.assertRaises(ValueError):
            target._publish_state(replace(target.state, key=TargetKey(123456, "Group", 101)))
        self.assertEqual(target.kind, "Zone")

    def test_old_snapshots_remain_unchanged_after_refresh_and_commands(self):
        old = self.location.refresh_and_snapshot(True)
        original_target = self.location.lights[self.zone_key]
        self.api.zones = [zone(isOn=False, lightBrightnessId=10, colorId=4)]
        new = self.location.refresh_and_snapshot(True)
        self.assertIs(self.location.lights[self.zone_key], original_target)
        self.assertTrue(old[self.zone_key].is_on)
        self.assertEqual(old[self.zone_key].brightness, 128)
        self.assertFalse(new[self.zone_key].is_on)
        self.assertEqual(new[self.zone_key].brightness, 255)
        original_target.turn_on()
        self.assertFalse(new[self.zone_key].is_on)
        self.assertTrue(self.location.snapshot[self.zone_key].is_on)

    def test_key_and_state_are_frozen_and_validate_direct_construction(self):
        state = LightState(self.zone_key, "Zone", False, 128, None)
        with self.assertRaises(FrozenInstanceError):
            state.is_on = True
        with self.assertRaises(FrozenInstanceError):
            self.zone_key.kind = "Group"
        for bad_key in [(True, "Zone", 1), (1, "Zone", 1.0), (1, "Device", 1)]:
            with self.subTest(bad_key=bad_key), self.assertRaises(ValueError):
                TargetKey(*bad_key)
        with self.assertRaises(ValueError):
            replace(state, brightness=256)
        self.assertNotEqual(self.zone_key, TargetKey(999999, "Zone", 101))

    def test_canonical_decimal_strings_are_normalized(self):
        self.api.zones = [zone("101", lightBrightnessId="5", colorId="11")]
        self.api.groups = [group("202", brightnessId="0", colorId=None)]
        state = self.location.refresh_and_snapshot(True)
        self.assertEqual(state[self.zone_key].brightness, 128)
        self.assertEqual(state[self.zone_key].color_id, 11)
        self.assertEqual(state[self.group_key].brightness, 0)
        self.assertIsNone(state[self.group_key].color_id)

    def test_invalid_zone_values_preserve_the_entire_previous_snapshot(self):
        old = self.location.refresh_and_snapshot(True)
        objects = self.location.lights
        invalid = {
            "id": [True, 0, -1, 1.5, float("nan"), float("inf"), "01", "+1", "1.0"],
            "isZone": ["false", "true", 0, None],
            "isOn": ["false", "true", 0, None],
            "lightBrightnessId": [True, -1, 11, 500, 1.5, float("nan"), "1.0", None],
            "colorId": [True, -1, 1.5, float("inf"), "false"],
            "name": [None, 123, "", "   "],
        }
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.api.zones = [zone(**{field: value})]
                    previous_calls = len(self.api.calls)
                    with self.assertRaises(ApiError):
                        self.location.refresh_devices(True)
                    self.assertEqual(len(self.api.calls), previous_calls + 1)
                    self.assertEqual(self.location.snapshot, old)
                    for key, target in objects.items():
                        self.assertIs(self.location.lights[key], target)

    def test_invalid_group_rolls_back_valid_zone_changes(self):
        old = self.location.refresh_and_snapshot(True)
        target = self.location.lights[self.zone_key]
        self.api.zones = [zone(isOn=False)]
        self.api.groups = [group(isOn="false")]
        with self.assertRaises(ApiError):
            self.location.refresh_devices(True)
        self.assertEqual(self.location.snapshot, old)
        self.assertIs(self.location.lights[self.zone_key], target)

    def test_failed_inventory_envelopes_preserve_the_previous_snapshot(self):
        old = self.location.refresh_and_snapshot(True)
        for source, zones, groups, expected_calls in (
            ("zones", {"success": False, "data": []}, [group()], 1),
            ("groups", [zone(isOn=False)], {"success": False, "data": [group(303)]}, 2),
        ):
            with self.subTest(source=source):
                self.api.calls.clear()
                self.api.zones, self.api.groups = zones, groups
                with self.assertRaises(ApiError):
                    self.location.refresh_devices(True)
                self.assertEqual(len(self.api.calls), expected_calls)
                self.assertEqual(self.location.snapshot, old)

    def test_successful_empty_inventory_envelopes_clear_previous_targets(self):
        self.assertTrue(self.location.refresh_and_snapshot(True))
        self.api.zones = {"success": True, "data": []}
        self.api.groups = {"data": []}
        self.assertEqual(self.location.refresh_and_snapshot(True), {})

    def test_duplicate_keys_within_either_collection_are_rejected(self):
        old = self.location.refresh_and_snapshot(True)
        for zones, groups in [([zone(101), zone("101")], [group()]),
                              ([zone()], [group(202), group("202")])]:
            with self.subTest(zones=zones, groups=groups):
                self.api.zones, self.api.groups = zones, groups
                with self.assertRaisesRegex(ApiError, "Duplicate Haven") as raised:
                    self.location.refresh_devices(True)
                for key in old:
                    self.assertNotIn(str(key.remote_id), str(raised.exception))
                self.assertNotIn(str(self.location.location_id), str(raised.exception))
                self.assertEqual(self.location.snapshot, old)

    def test_successful_commands_replace_state_only_after_acceptance(self):
        self.location.refresh_devices(True)
        target = self.location.lights[self.zone_key]
        actions = [(target.turn_off, ()), (target.turn_on, ()),
                   (target.set_brightness, (8,)), (target.set_color, (4,))]
        for action, args in actions:
            with self.subTest(action=action.__name__):
                before = target.state
                self.api.command_error = ApiError("Rejected", code=429, retry_after=60)
                with self.assertRaises(ApiError):
                    action(*args)
                self.assertIs(target.state, before)
                self.api.command_error = None
                action(*args)
                self.assertIsNot(target.state, before)
        self.assertEqual(target.brightness, 204)
        self.assertEqual(target.color_id, 4)

    def test_invalid_command_values_do_not_send_requests(self):
        self.location.refresh_devices(True)
        target = self.location.lights[self.zone_key]
        before = len(self.api.calls)
        for method, value in [(target.set_brightness, -1), (target.set_brightness, 11),
                              (target.set_brightness, True), (target.set_brightness, 1.5),
                              (target.set_color, False), (target.set_color, -1)]:
            with self.subTest(method=method, value=value), self.assertRaises(ApiError):
                method(value)
        self.assertEqual(len(self.api.calls), before)

    def test_batch_rejects_invalid_commands_before_sending_anything(self):
        before = self.location.refresh_and_snapshot(True)
        sent = len(self.api.calls)
        invalid = [
            [("turn_on", ()), ("_publish_state", (before[self.zone_key],))],
            [("turn_on", ()), ("set_brightness", (11,))],
            [("turn_on", ()), ("set_color", (False,))],
            [("turn_on", ()), ("turn_off", (1,))],
            [("turn_on", ()), ("reset_legacy_color", (1,))],
            [("turn_on", ()), ("stop_effect", ())],
            [("turn_on", ()), ("set_color", 4)],
            [("turn_on", ()), ("turn_off",)],
            None,
        ]
        for commands in invalid:
            with self.subTest(commands=commands), self.assertRaises(ApiError):
                self.location.execute_commands(self.zone_key, commands)
            self.assertEqual(len(self.api.calls), sent)
            self.assertEqual(self.location.snapshot, before)
        with self.assertRaises(ApiError):
            self.location.execute_commands(TargetKey(999999, "Zone", 101), [("turn_on", ())])
        self.assertEqual(len(self.api.calls), sent)

    def test_legacy_color_reset_changes_only_the_historical_color_ids(self):
        for color_id in (12, 17, 24, 1, 8, 11, 13, 30, None, 999):
            with self.subTest(color_id=color_id):
                self.api.zones = [zone(isOn=False, colorId=color_id)]
                previous = self.location.refresh_and_snapshot(True)
                before = len(self.api.calls)
                snapshot = self.location.execute_commands(
                    self.zone_key, [("reset_legacy_color", ()), ("turn_on", ())]
                )
                expected = []
                if color_id in (12, 17, 24):
                    expected.append(("/Commands/SetColor", {
                        "id": 101, "type": "Zone", "colorId": 1,
                    }))
                expected.append(("/Commands/On", {"id": 101, "type": "Zone"}))
                self.assertEqual(
                    [(path, kwargs["json"]) for method, path, kwargs in self.api.calls[before:]],
                    expected,
                )
                state = snapshot[self.zone_key]
                self.assertEqual(state.color_id, 1 if color_id in (12, 17, 24) else color_id)
                self.assertEqual(state.brightness, 128)
                self.assertTrue(state.is_on)
                self.assertEqual(snapshot[self.group_key], previous[self.group_key])

    def test_legacy_color_reset_rejects_native_patterns_without_sending_on(self):
        for key in (self.zone_key, self.group_key):
            for color_id in (33, 34, 35):
                with self.subTest(kind=key.kind, color_id=color_id):
                    self.api.zones = [zone(isOn=False, colorId=color_id)]
                    self.api.groups = [group(isOn=False, colorId=color_id)]
                    previous = self.location.refresh_and_snapshot(True)
                    before = len(self.api.calls)
                    with self.assertRaisesRegex(
                        ApiError, "Native Haven pattern controls are not supported; use the Haven app"
                    ):
                        self.location.execute_commands(
                            key, [("reset_legacy_color", ()), ("turn_on", ())]
                        )
                    self.assertEqual(len(self.api.calls), before)
                    self.assertEqual(self.location.snapshot, previous)

    def test_legacy_color_reset_uses_the_preceding_commands_state(self):
        cases = (
            (11, ("set_color", (12,)), [12, 1], 1),
            (12, ("set_color", (25,)), [25], 25),
            (33, ("set_color", (12,)), [12, 1], 1),
            (34, ("set_color", (25,)), [25], 25),
            (35, ("set_white", ()), [1], 1),
            (6, ("set_white", ()), [6], 6),
        )
        for initial, preceding, expected_colors, expected in cases:
            with self.subTest(initial=initial, preceding=preceding):
                self.api.zones = [zone(isOn=False, colorId=initial)]
                self.location.refresh_devices(True)
                before = len(self.api.calls)
                snapshot = self.location.execute_commands(self.zone_key, [
                    preceding, ("reset_legacy_color", ()), ("turn_on", ()),
                ])
                colors = [kwargs["json"]["colorId"]
                          for _method, path, kwargs in self.api.calls[before:]
                          if path == "/Commands/SetColor"]
                self.assertEqual(colors, expected_colors)
                self.assertEqual(snapshot[self.zone_key].color_id, expected)
                self.assertTrue(snapshot[self.zone_key].is_on)

    def test_legacy_color_reset_preflights_prior_commands_before_any_request(self):
        for color_id in (33, 34, 35):
            for change_color in (False, True):
                with self.subTest(color_id=color_id, change_color=change_color):
                    self.api.zones = [zone(isOn=False, colorId=11 if change_color else color_id)]
                    previous = self.location.refresh_and_snapshot(True)
                    before = len(self.api.calls)
                    commands = [("set_color", (color_id,))] if change_color else []
                    commands += [
                        ("set_brightness", (8,)), ("reset_legacy_color", ()), ("turn_on", ()),
                    ]
                    with self.assertRaisesRegex(
                        ApiError, "Native Haven pattern controls are not supported; use the Haven app"
                    ):
                        self.location.execute_commands(self.zone_key, commands)
                    self.assertEqual(len(self.api.calls), before)
                    self.assertEqual(self.location.snapshot, previous)

    def test_failed_legacy_color_reset_does_not_send_on_or_publish_white(self):
        self.api.zones = [zone(isOn=False, colorId=12)]
        previous = self.location.refresh_and_snapshot(True)
        before = len(self.api.calls)
        self.api.command_error = ApiError("Rejected reset", code=400)
        with self.assertRaisesRegex(ApiError, "Rejected reset"):
            self.location.execute_commands(
                self.zone_key, [("reset_legacy_color", ()), ("turn_on", ())]
            )
        self.assertEqual([path for _method, path, _kwargs in self.api.calls[before:]], [
            "/Commands/SetColor",
        ])
        self.assertEqual(self.location.snapshot, previous)

    def test_batch_preserves_completed_state_after_a_later_command_failure(self):
        before = self.location.refresh_and_snapshot(True)
        failure = ApiError("Rate limited", code=429, retry_after=120)
        attempts = []

        def reject_second(path, kwargs):
            attempts.append((path, kwargs))
            if len(attempts) == 2:
                raise failure

        self.api.on_command = reject_second
        with self.assertRaises(ApiError) as raised:
            self.location.execute_commands(
                self.zone_key,
                [("set_brightness", (8,)), ("set_color", (4,)), ("turn_off", ())],
            )
        self.assertIs(raised.exception, failure)
        self.assertEqual(len(attempts), 2)
        state = self.location.snapshot[self.zone_key]
        self.assertTrue(state.is_on)
        self.assertEqual(state.brightness, 204)
        self.assertEqual(state.color_id, before[self.zone_key].color_id)
        self.assertEqual(before[self.zone_key].brightness, 128)

    def test_batch_keeps_poll_from_interleaving_between_commands(self):
        observed = ObservedLock(notify_at=4, reentrant=True)
        self.location._refresh_lock = observed
        self.location.refresh_devices(True)
        in_command, release = threading.Event(), threading.Event()

        def wait_for_first_command(_path, _kwargs):
            if not in_command.is_set():
                in_command.set()
                if not release.wait(3):
                    raise AssertionError("Test did not release command fixture")

        self.api.on_command = wait_for_first_command
        with ThreadPoolExecutor(max_workers=2) as executor:
            commanding = executor.submit(
                self.location.execute_commands,
                self.zone_key,
                [("set_brightness", (8,)), ("set_color", (4,))],
            )
            try:
                self.assertTrue(in_command.wait(3))
                refreshing = executor.submit(self.location.refresh_devices, True)
                self.assertTrue(observed.entered.wait(3))
                self.assertEqual([method for method, _, _ in self.api.calls], ["GET", "GET", "POST"])
            finally:
                release.set()
            commanded = commanding.result(timeout=3)
            refreshing.result(timeout=3)
        self.assertEqual(commanded[self.zone_key].brightness, 204)
        self.assertEqual(commanded[self.zone_key].color_id, 4)
        self.assertEqual(
            [method for method, _, _ in self.api.calls],
            ["GET", "GET", "POST", "POST", "GET", "GET"],
        )

    def test_removed_light_handle_stays_retired_when_same_id_returns(self):
        old = self.location.get_lights()[self.zone_key]
        for rows in ([], [zone(isOn=False)]):
            self.api.zones = rows
            self.location.refresh_devices(force=True)
            with self.assertRaises(ApiError):
                old.turn_on()
        self.assertFalse(any(method == "POST" for method, _, _ in self.api.calls))

        current = self.location.lights[self.zone_key]
        self.assertIsNot(current, old)
        current.turn_on()
        self.assertTrue(self.location.snapshot[self.zone_key].is_on)
        self.assertEqual(sum(method == "POST" for method, _, _ in self.api.calls), 1)

    def test_batch_resolves_current_target_after_a_queued_removal_poll(self):
        observed = ObservedLock(notify_at=3, reentrant=True)
        self.location._refresh_lock = observed
        self.location.refresh_devices(True)
        self.api.zones = []
        in_group, release = threading.Event(), threading.Event()

        def wait_for_group():
            in_group.set()
            if not release.wait(3):
                raise AssertionError("Test did not release group fixture")

        self.api.on_group = wait_for_group
        with ThreadPoolExecutor(max_workers=2) as executor:
            refreshing = executor.submit(self.location.refresh_devices, True)
            try:
                self.assertTrue(in_group.wait(3))
                commanding = executor.submit(
                    self.location.execute_commands, self.zone_key, [("turn_on", ())]
                )
                self.assertTrue(observed.entered.wait(3))
            finally:
                release.set()
            refreshing.result(timeout=3)
            with self.assertRaisesRegex(ApiError, "no longer"):
                commanding.result(timeout=3)
        self.assertNotIn(self.zone_key, self.location.snapshot)
        self.assertFalse(any(method == "POST" for method, _, _ in self.api.calls))

    def test_snapshot_does_not_wait_for_a_network_response(self):
        old = self.location.refresh_and_snapshot(True)
        entered, release = threading.Event(), threading.Event()

        def wait_for_network():
            entered.set()
            if not release.wait(3):
                raise AssertionError("Test did not release network fixture")

        self.api.on_zone = wait_for_network
        with ThreadPoolExecutor(max_workers=2) as executor:
            refreshing = executor.submit(self.location.refresh_devices, True)
            try:
                self.assertTrue(entered.wait(3))
                snapshot = executor.submit(lambda: self.location.snapshot).result(timeout=1)
                self.assertEqual(snapshot, old)
            finally:
                release.set()
            refreshing.result(timeout=3)

    def test_command_waits_for_poll_publication_and_cannot_be_overwritten(self):
        observed = ObservedLock(notify_at=3)
        self.location._refresh_lock = observed
        self.api.zones = [zone(isOn=False)]
        self.location.refresh_devices(True)  # First operation, creates shared locks.
        target = self.location.lights[self.zone_key]
        in_group, release = threading.Event(), threading.Event()

        def wait_for_group():
            in_group.set()
            if not release.wait(3):
                raise AssertionError("Test did not release group fixture")

        self.api.on_group = wait_for_group
        with ThreadPoolExecutor(max_workers=2) as executor:
            refreshing = executor.submit(self.location.refresh_devices, True)
            try:
                self.assertTrue(in_group.wait(3))
                commanding = executor.submit(target.turn_on)
                self.assertTrue(observed.entered.wait(3))
                self.assertFalse(any(method == "POST" for method, _, _ in self.api.calls))
            finally:
                release.set()
            refreshing.result(timeout=3)
            commanding.result(timeout=3)
        self.assertTrue(self.location.snapshot[self.zone_key].is_on)

    def test_valid_empty_inventory_is_cached(self):
        self.api.zones = []
        self.api.groups = []
        self.assertEqual(self.location.refresh_and_snapshot(True), {})
        for _ in range(8):
            self.assertEqual(self.location.get_lights(), {})
        self.assertEqual(len(self.api.calls), 2)

    def test_invalid_discovery_identifiers_raise_api_errors(self):
        for value in [None, True, 0, -1, 1.5, "1.0"]:
            with self.subTest(value=value), self.assertRaises(ApiError):
                self.api.user = {"defaultLocationId": value}
                Location.discover(self.api)
        self.api.user = {"defaultLocationId": "123456"}
        self.assertEqual(set(Location.discover(self.api)), {123456})


if __name__ == "__main__":
    unittest.main()
