"""One-request and legacy-fallback contracts at the offline HTTP boundary."""

from copy import deepcopy

import requests

from test_api_limits import OfflineHavenTest, group, response, zone

from havenlighting.devices.location import Location
from havenlighting.exceptions import ApiError
from havenlighting.models import TargetKey
from havenlighting.summary_inventory import SUMMARY_ENDPOINT, parse_controller_health


def summary():
    return {
        "locationId": 12345,
        "name": "Test location",
        "lights": [{"id": 1204, "name": "Not a separate HA target"}],
        "zones": [{
            "zoneId": 101, "name": "Front", "status": "OFF", "lightingStatusId": 1,
            "lightBrightnessId": 3, "colorId": 1, "lightColorId": None, "isConnected": True,
        }],
        "groups": [{
            "groupId": 101, "groupName": "All", "groupType": "Zone", "isOn": True,
            "lightingStatus": 1, "brightnessId": 3, "colorId": -1, "lights": [{"id": 929}],
        }],
        "colorDefinitions": [],
    }


def verification_replies():
    """Summary first, then the authoritative pair for the one-time check."""
    return [
        response(data=summary()),
        response(data=[{**zone(is_on=False), "lightBrightnessId": 3}]),
        response(data=[{**group(101), "colorId": None, "brightnessId": 3}]),
    ]


class SummaryInventoryTests(OfflineHavenTest):
    def setUp(self):
        super().setUp()
        self.location = Location(self.credentials, 12345)
        self.group_key = TargetKey(12345, "Group", 101)

    def test_compatible_summary_is_one_read_and_preserves_typed_targets(self):
        changed = summary()
        changed["zones"][0]["status"] = "ON"
        self.request.side_effect = [*verification_replies(), response(data=changed)]
        old = self.location.refresh_and_snapshot()
        self.assertEqual(set(old), {self.zone_key, self.group_key})
        self.assertFalse(old[self.zone_key].is_on)
        self.assertTrue(old[self.group_key].is_on)
        self.assertEqual(old[self.zone_key].brightness, 76)
        self.assertIsNone(old[self.group_key].color_id)
        old_targets = self.location.lights
        self.assertTrue(self.location.refresh_and_snapshot(force=True)[self.zone_key].is_on)
        self.assertFalse(old[self.zone_key].is_on)
        for key, target in old_targets.items():
            self.assertIs(self.location.lights[key], target)
        paths = [call.args[1] for call in self.request.call_args_list]
        self.assertEqual(len(paths), 4)
        self.assertTrue(paths[0].endswith(f"{SUMMARY_ENDPOINT}/12345"))
        self.assertIn("/LightAndZones/OrderedList/", paths[1])
        self.assertIn("/Group/AllGroupsByLocation/", paths[2])
        self.assertEqual(paths[0], paths[3])

    def test_first_inventory_uses_verified_location_name_before_owner_fallback(self):
        self.request.side_effect = [
            response(data={"defaultLocationId": 12345, "firstName": "Account owner"}),
            *verification_replies(),
        ]
        location = Location.discover(self.credentials)[12345]
        location.refresh_devices()
        self.assertEqual(location.name, "Test location")

    def test_unsupported_and_incompatible_summaries_fall_back_only_once(self):
        unsupported_scale = summary()
        unsupported_scale["zones"][0]["lightBrightnessId"] = 62
        no_targets = {**summary(), "zones": [], "groups": []}
        missing_groups = summary()
        del missing_groups["groups"]
        duplicate = summary()
        duplicate["zones"] *= 2
        for first in (response(404), response(405), response(501),
                      response(data=unsupported_scale), response(data=no_targets),
                      response(data=missing_groups), response(data=duplicate),
                      response(data={**summary(), "success": False})):
            with self.subTest(status=first.status_code, data=first.content):
                self.request.reset_mock()
                self.location = Location(self.credentials, 12345)
                self.request.side_effect = [
                    first, response(data=[zone()]), response(data=[group(101)]),
                    response(data=[zone()]), response(data=[group(101)]),
                ]
                for _ in range(2):
                    self.assertEqual(set(self.location.refresh_and_snapshot(force=True)),
                                     {self.zone_key, self.group_key})
                paths = [call.args[1] for call in self.request.call_args_list]
                self.assertEqual(len(paths), 5)
                self.assertEqual(sum(SUMMARY_ENDPOINT in path for path in paths), 1)

    def test_summary_rate_limit_preserves_gate_and_never_falls_back(self):
        self.request.side_effect = [
            *verification_replies(), response(429, headers={"Retry-After": "1200"}),
            response(data=summary()),
        ]
        cached = self.location.refresh_and_snapshot()
        for _ in range(2):
            with self.assertRaises(ApiError) as rejection:
                self.location.refresh_devices(force=True)
            self.assertEqual(rejection.exception.code, 429)
            self.assertEqual(self.location.snapshot, cached)
        self.assertEqual(self.request.call_count, 4)
        self.clock.advance(1200)
        self.location.refresh_devices(force=True)
        self.assertEqual(self.request.call_count, 5)
        self.assertTrue(all(SUMMARY_ENDPOINT in call.args[1]
                            for call in self.request.call_args_list[3:]))

    def test_transient_and_auth_failures_leave_cached_state_without_fallback(self):
        recovered = summary()
        recovered["zones"][0]["status"] = "ON"
        for failed_reply, error_type in (
            (response(403), ApiError),
            (response(500), ApiError),
            (response(data={**summary(), "success": False}), ApiError),
            (requests.Timeout("synthetic timeout"), ApiError),
        ):
            with self.subTest(failed_reply=failed_reply):
                self.request.reset_mock()
                location = Location(self.credentials, 12345)
                self.request.side_effect = [*verification_replies(), failed_reply, response(data=recovered)]
                initial = location.refresh_and_snapshot()
                with self.assertRaises(error_type):
                    location.refresh_devices(force=True)
                self.assertEqual(location.snapshot, initial)
                self.assertEqual(self.request.call_count, 4)
                location.refresh_devices(force=True)
                self.assertTrue(location.snapshot[self.zone_key].is_on)
                self.assertEqual(self.request.call_count, 5)
                self.assertTrue(all(SUMMARY_ENDPOINT in call.args[1]
                                    for call in self.request.call_args_list[3:]))

    def test_failed_fallback_preserves_entire_previous_inventory(self):
        invalid = deepcopy(summary())
        invalid["groups"][0]["brightnessId"] = 62
        self.request.side_effect = [
            *verification_replies(), response(data=invalid),
            response(data=[zone()]), response(500),
        ]
        initial = self.location.refresh_and_snapshot()
        with self.assertRaises(ApiError):
            self.location.refresh_devices(force=True)
        self.assertEqual(self.location.snapshot, initial)
        self.assertEqual(self.request.call_count, 6)

    def test_unexpected_location_id_is_not_a_compatibility_fallback(self):
        self.request.side_effect = [
            *verification_replies(), response(data={**summary(), "locationId": 999}),
            response(data=summary()),
        ]
        previous = self.location.refresh_and_snapshot()
        with self.assertRaisesRegex(ApiError, "another location"):
            self.location.refresh_devices(force=True)
        self.assertEqual(self.location.snapshot, previous)
        self.location.refresh_devices(force=True)
        self.assertEqual(self.request.call_count, 5)
        self.assertTrue(all(SUMMARY_ENDPOINT in call.args[1]
                            for call in self.request.call_args_list[3:]))

    def test_partial_summary_cannot_hide_legacy_group_and_probe_does_not_repeat(self):
        self.request.side_effect = [
            response(data={**summary(), "groups": []}),
            response(data=[zone()]), response(data=[group(101)]),
            response(data=[zone()]), response(data=[group(101)]),
        ]
        for _ in range(2):
            self.assertEqual(set(self.location.refresh_and_snapshot(force=True)),
                             {self.zone_key, self.group_key})
        self.assertNotEqual(self.location.name, "Test location")
        self.assertEqual(self.request.call_count, 5)
        self.assertEqual(sum(SUMMARY_ENDPOINT in call.args[1]
                             for call in self.request.call_args_list), 1)

    def test_rate_limit_during_one_time_identity_comparison_stops_legacy_pair(self):
        self.request.side_effect = [response(data=summary()), response(429)]
        with self.assertRaises(ApiError) as rejection:
            self.location.refresh_devices(force=True)
        self.assertEqual(rejection.exception.code, 429)
        self.assertEqual(self.request.call_count, 2)
        self.assertEqual(self.location.snapshot, {})

    def test_confirmed_topology_change_gets_one_comparison_then_one_read(self):
        changed = {**summary(), "zones": [], "groups": []}
        self.request.side_effect = [
            *verification_replies(), response(data=changed),
            response(data=[]), response(data=[]), response(data=changed),
        ]
        self.location.refresh_devices()
        self.assertEqual(set(self.location.refresh_and_snapshot(force=True)), set())
        self.assertEqual(self.request.call_count, 6)
        self.assertEqual(set(self.location.refresh_and_snapshot(force=True)), set())
        self.assertEqual(self.request.call_count, 7)
        self.assertIn(SUMMARY_ENDPOINT, self.request.call_args.args[1])

    def test_topology_drift_mismatch_returns_to_legacy_without_hiding_group(self):
        self.request.side_effect = [
            *verification_replies(), response(data={**summary(), "groups": []}),
            response(data=[zone()]), response(data=[group(101)]),
            response(data=[zone()]), response(data=[group(101)]),
        ]
        self.location.refresh_devices()
        for _ in range(2):
            self.assertEqual(set(self.location.refresh_and_snapshot(force=True)),
                             {self.zone_key, self.group_key})
        self.assertEqual(self.request.call_count, 8)
        self.assertEqual(sum(SUMMARY_ENDPOINT in call.args[1]
                             for call in self.request.call_args_list), 2)

    def test_controller_counts_require_matching_location_and_nonnegative_consistent_integers(self):
        data = {
            **summary(), "controllersCount": 3, "controllersConnectedCount": 1,
            "controllersSyncedCount": 3,
        }
        valid = parse_controller_health(data, 12345)
        self.assertEqual((valid.total, valid.connected, valid.synced), (3, 1, 3))
        for update in (
            {"controllersCount": True}, {"controllersConnectedCount": "1"},
            {"controllersSyncedCount": -1}, {"controllersConnectedCount": 4},
            {"controllersSyncedCount": 4}, {"locationId": 999},
            {"success": False}, {"controllersSyncedCount": None},
        ):
            with self.subTest(update=update):
                self.assertIsNone(parse_controller_health({**data, **update}, 12345))
