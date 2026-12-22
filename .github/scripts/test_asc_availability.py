import json
import unittest
import os
import runpy
import sys
import urllib.error
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import Mock, patch

from asc_availability import report_availability


class TerritoryTests(unittest.TestCase):
    def setUp(self):
        # Redacted projection of the eight territory flags from the 22 December 2026 read-only report (51094162697).
        self.fixture = json.loads((Path(__file__).parent / "fixtures/territory_availability.json").read_text())
        self.record = {"data": {"id": "abc", "attributes": {"availableInNewTerritories": False}}}

    def report(self, expected, *pages):
        call = Mock(side_effect=[self.record, *pages])
        lines = []
        result = report_availability(call, "app", expected, lines.append)
        self.assertTrue(all(c.args[0] == "GET" for c in call.call_args_list))
        self.assertEqual(call.call_args_list[0].args[1], "/v1/apps/app/appAvailabilityV2")
        self.assertIn("/v2/appAvailabilities/abc/territoryAvailabilities?include=territory", call.call_args_list[1].args[1])
        self.assertIs(result, self.record)
        return "\n".join(lines)

    def test_recorded_rollout(self):
        report = self.report(["GBR", "USA", "AUS", "CAN", "IND", "IRL", "NZL", "SGP"], self.fixture)
        self.assertIn("missing: AUS,CAN,IND,IRL,NZL,SGP, unexpected: none", report)
        self.assertIn("::warning::", report)
        self.assertIn("availability requested: AUS=False, CAN=False, GBR=True, IND=False, IRL=False, NZL=False, SGP=False, USA=True", report)
        self.assertIn("availability live: GBR,USA", report)

    def test_missing_and_unexpected_are_separate(self):
        report = self.report(["GBR", "CAN"], self.fixture)
        self.assertIn("availability live: GBR,USA", report)
        self.assertIn("::warning::", report)
        self.assertIn("missing: CAN", report)
        self.assertIn("unexpected: USA", report)

    def test_match_does_not_warn(self):
        self.assertNotIn("warning", self.report(["USA", "GBR"], self.fixture))

    def test_pagination(self):
        self.fixture["links"]["next"] = "https://api.appstoreconnect.apple.com/v2/appAvailabilities/abc/territoryAvailabilities?cursor=two"
        last = {"data": [self.fixture["data"].pop()]}
        self.assertNotIn("warning", self.report(["GBR", "USA"], self.fixture, last))

    def test_bad_response_is_not_a_match(self):
        for bad in ({}, {"data": []}, {"data": [{"attributes": {"available": False}}]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.report(["CAN"], bad)

    def test_rejects_missing_record_fields_and_duplicate_territories(self):
        with self.assertRaises(ValueError):
            report_availability(Mock(return_value={}), "app", ["GBR"])
        self.fixture["data"].append(self.fixture["data"][0])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.report(["GBR"], self.fixture)

    def test_repeated_page_fails(self):
        self.fixture["links"]["next"] = "https://api.appstoreconnect.apple.com/v2/appAvailabilities/abc/territoryAvailabilities?include=territory&limit=200"
        with self.assertRaisesRegex(ValueError, "Repeated"):
            self.report(["GBR"], self.fixture)

    def test_no_spec_warns_and_bad_spec_fails(self):
        self.assertIn("::warning::", self.report(None, self.fixture))
        with self.assertRaises(ValueError):
            self.report(["Invalid"], self.fixture)

    def test_no_record_warns(self):
        lines = []
        self.assertIsNone(report_availability(Mock(return_value=None), "app", ["CAN"], lines.append))
        self.assertIn("::warning::", lines[0])

    def test_untrusted_next_link_is_rejected(self):
        self.fixture["links"]["next"] = "https://example.com/next"
        with self.assertRaises(ValueError):
            self.report(["GBR", "USA"], self.fixture)

    def test_missing_relationship_or_non_boolean_is_rejected(self):
        self.fixture["data"][0]["attributes"]["available"] = "false"
        with self.assertRaises(ValueError):
            self.report(["GBR", "USA"], self.fixture)


class MetadataScriptTests(unittest.TestCase):
    def run_report(self, *, available=True, only=True):
        calls = []

        def request(req, timeout):
            calls.append(req.get_method())
            path = req.full_url.split("?")[0]
            if path.endswith("/apps"):
                data = {"data": [{"id": "123", "attributes": {"bundleId": "app.latchwell.ios"}}]}
            elif path.endswith("/appAvailabilityV2"):
                if not available:
                    raise urllib.error.HTTPError(path, 403, "Forbidden", {}, BytesIO(b"denied"))
                data = {"data": {"id": "abc", "attributes": {"availableInNewTerritories": False}}}
            elif path.endswith("/territoryAvailabilities"):
                data = json.loads((Path(__file__).parent / "fixtures/territory_availability.json").read_text())
            elif path.endswith("/appStoreVersions") and not only:
                data = {"data": []}
            else:
                self.fail("unexpected endpoint")
            return BytesIO(json.dumps(data).encode())

        with TemporaryDirectory() as tmp:
            metadata = Path(tmp) / "metadata.json"
            metadata.write_text(json.dumps({"availability": ["CAN"], "version": {"versionString": "2.0"}}))
            env = {"AVAILABILITY_ONLY": "1" if only else "0", "APPLY": "1" if only else "0",
                   "SUBMIT": "1", "ASC_KEY_B64": "", "ASC_ISSUER_ID": "", "ASC_KEY_ID": ""}
            output = StringIO()
            with (patch.dict(os.environ, env, clear=True), patch.dict(sys.modules, {"jwt": Mock()}),
                  patch.object(sys, "argv", ["asc_metadata.py", str(metadata)]),
                  patch("urllib.request.urlopen", side_effect=request), redirect_stdout(output),
                  self.assertRaises(SystemExit) as result):
                runpy.run_path(str(Path(__file__).with_name("asc_metadata.py")))
        self.assertEqual(set(calls), {"GET"})
        return result.exception.code, output.getvalue()

    def test_read_only_overrides_apply_and_submit(self):
        code, text = self.run_report()
        self.assertEqual(code, 0)
        self.assertIn("missing: CAN", text)

    def test_report_even_without_matching_version(self):
        code, text = self.run_report(only=False)
        self.assertEqual(code, 0)
        self.assertIn("missing: CAN", text)
        self.assertIn("no version 2.0", text)

    def test_failed_read_is_not_an_absent_record(self):
        code, _ = self.run_report(available=False)
        self.assertIn("403", str(code))


if __name__ == "__main__":
    unittest.main()
