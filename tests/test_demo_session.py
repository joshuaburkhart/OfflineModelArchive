"""Offline regression tests for the dashboard's server-lifetime demo decisions."""

import http.client
import json
import threading
import unittest
from itertools import product
from urllib.parse import quote

from offline_model_archive.dashboard.server import DashboardServer, DemoProvider, make_handler


class DemoSession(unittest.TestCase):
    def setUp(self) -> None:
        self.server = DashboardServer(("127.0.0.1", 0), make_handler(DemoProvider(), "test"))
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(
        self, path: str, method: str = "GET", status: int = 200, token: str = "test"
    ) -> bytes:
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            conn.request(method, path, headers={"X-OMA-Token": token})
            response = conn.getresponse()
            self.assertEqual(response.status, status)
            return response.read()
        finally:
            conn.close()

    def test_decisions_follow_proposals_across_settings(self) -> None:
        rows = json.loads(self.request("/frontier.json"))["proposals"]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["keep"]["id"], rows[1]["keep"]["id"])
        expected = {}
        for row, action in zip(rows, ["approve", "approve", "reject"], strict=True):
            path = f"/api/replacements/{quote(row['id'], safe='')}/{action}"
            self.request(path, "POST", 403, token="wrong")
            result = json.loads(self.request(path, "POST"))
            expected[row["id"]] = result["status"]
            self.request(path, "POST", 409)
        self.assertEqual(list(expected.values()), ["approved", "approved", "rejected"])
        for ctx, rate, mode in product([8, 16, 32, 128], [0.4, 0.2], ["anderson", "manual"]):
            path = f"/frontier.json?context_k={ctx}&kwh_rate={rate}&weight_mode={mode}"
            props = json.loads(self.request(path))["proposals"]
            self.assertEqual({p["id"]: p["status"] for p in props}, expected)
        page = self.request("/").decode()
        data = json.loads(page.split('id="initial" type="application/json">')[1].split("</script>")[0])
        self.assertEqual(data["mode"], "demo")
        self.assertEqual({p["id"]: p["status"] for p in data["frontier"]["proposals"]}, expected)
        fresh = DemoProvider().frontier()
        self.assertTrue(all(p["status"] == "proposed" for p in fresh["proposals"]))

    def test_demo_actions_have_no_archive_effects(self) -> None:
        from unittest.mock import patch

        provider = DemoProvider()
        proposal = provider.frontier()["proposals"][0]
        with (
            patch("offline_model_archive.scan.replace.approve") as approve,
            patch("offline_model_archive.scan.replace.reject") as reject,
            patch("offline_model_archive.events.write_json_atomic") as write,
        ):
            provider.decide(proposal["id"], "approve")
            updated = provider.save_storage({"allocation_gb": 1199})
            self.assertEqual(updated["settings"]["allocation_gb"], 1199)
            self.assertEqual(DemoProvider().storage()["settings"]["allocation_gb"], 1200)
            approve.assert_not_called()
            reject.assert_not_called()
            write.assert_not_called()
