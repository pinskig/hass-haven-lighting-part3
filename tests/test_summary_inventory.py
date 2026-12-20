"""One-request and legacy-fallback contracts at the offline HTTP boundary."""

from copy import deepcopy

import requests

from test_api_limits import OfflineHavenTest, group, response, zone

from havenlighting.devices.location import Location
from havenlighting.exceptions import ApiError
from havenlighting.models import TargetKey
from havenlighting.summary_inventory import SUMMARY_ENDPOINT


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


class SummaryInventoryTests(OfflineHavenTest):
    def setUp(self):
        super().setUp()
        self.location = Location(self.credentials, 12345)
        self.group_key = TargetKey(12345, "Group", 101)

    def test_compatible_summary_is_one_read_and_preserves_typed_targets(self):
        changed = summary()
        changed["zones"][0]["status"] = "ON"
        self.request.side_effect = [response(data=summary()), response(data=changed)]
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
        self.assertEqual(self.request.call_count, 2)
        self.assertTrue(all(call.args[1].endswith(f"{SUMMARY_ENDPOINT}/12345")
                            for call in self.request.call_args_list))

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
                      response(data=missing_groups), response(data=duplicate)):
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
            response(data=summary()), response(429, headers={"Retry-After": "1200"}),
            response(data=summary()),
        ]
        cached = self.location.refresh_and_snapshot()
        for _ in range(2):
            with self.assertRaises(ApiError) as rejection:
                self.location.refresh_devices(force=True)
            self.assertEqual(rejection.exception.code, 429)
            self.assertEqual(self.location.snapshot, cached)
        self.assertEqual(self.request.call_count, 2)
        self.clock.advance(1200)
        self.location.refresh_devices(force=True)
        self.assertEqual(self.request.call_count, 3)
        self.assertTrue(all(SUMMARY_ENDPOINT in call.args[1]
                            for call in self.request.call_args_list))

    def test_transient_and_auth_failures_leave_cached_state_without_fallback(self):
        for failed_reply, error_type in (
            (response(403), ApiError),
            (response(500), ApiError),
            (requests.Timeout("synthetic timeout"), ApiError),
        ):
            with self.subTest(failed_reply=failed_reply):
                self.request.reset_mock()
                location = Location(self.credentials, 12345)
                self.request.side_effect = [response(data=summary()), failed_reply, response(data=summary())]
                initial = location.refresh_and_snapshot()
                with self.assertRaises(error_type):
                    location.refresh_devices(force=True)
                self.assertEqual(location.snapshot, initial)
                location.refresh_devices(force=True)
                self.assertEqual(self.request.call_count, 3)
                self.assertTrue(all(SUMMARY_ENDPOINT in call.args[1]
                                    for call in self.request.call_args_list))

    def test_failed_fallback_preserves_entire_previous_inventory(self):
        invalid = deepcopy(summary())
        invalid["groups"][0]["brightnessId"] = 62
        self.request.side_effect = [
            response(data=summary()), response(data=invalid),
            response(data=[zone()]), response(500),
        ]
        initial = self.location.refresh_and_snapshot()
        with self.assertRaises(ApiError):
            self.location.refresh_devices(force=True)
        self.assertEqual(self.location.snapshot, initial)
        self.assertEqual(self.request.call_count, 4)

    def test_unexpected_location_id_is_not_a_compatibility_fallback(self):
        self.request.side_effect = [
            response(data=summary()), response(data={**summary(), "locationId": 999}),
            response(data=summary()),
        ]
        previous = self.location.refresh_and_snapshot()
        with self.assertRaisesRegex(ApiError, "another location"):
            self.location.refresh_devices(force=True)
        self.assertEqual(self.location.snapshot, previous)
        self.location.refresh_devices(force=True)
        self.assertEqual(self.request.call_count, 3)
        self.assertTrue(all(SUMMARY_ENDPOINT in call.args[1]
                            for call in self.request.call_args_list))
