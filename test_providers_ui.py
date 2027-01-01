import os, unittest
os.environ.setdefault("PLATFORM_SETTINGS_KEY", "test-settings-key-for-providers")
from platform.service import PlatformService
from platform import providers
from platform.http_api import dispatch

class ProviderConnectionTests(unittest.TestCase):
    def setUp(self):
        os.environ["PLATFORM_SETTINGS_KEY"] = "test-settings-key-for-providers"
        self.svc = PlatformService(":memory:")
        out = self.svc.signup("owner@firm.in", "password1234", "Owner", "Firm")
        self.ws = out["workspace_id"]; self.user = out["user_id"]
    def test_save_masked_not_connected_and_file_import_honest(self):
        r = providers.save_connection(self.svc, self.ws, self.user, "odoo",
            {"base_url": "https://odoo.example.com", "database": "db",
             "username": "admin", "api_key": "supersecretkey123"})
        self.assertTrue(r["saved"])
        lst = providers.list_connections(self.svc, self.ws, self.user)["providers"]
        odoo = [p for p in lst if p["provider"] == "odoo"][0]
        self.assertTrue(odoo["saved"]); self.assertIsNone(odoo["last_test_status"])
        self.assertNotIn("supersecretkey123", str(lst))
        busy = providers.test_connection(self.svc, self.ws, self.user, "busy")
        self.assertFalse(busy["ok"]); self.assertEqual(busy["status"], "file_import")
    def test_private_url_rejected_and_http_route(self):
        with self.assertRaises(Exception):
            providers.save_connection(self.svc, self.ws, self.user, "odoo",
                {"base_url": "http://127.0.0.1:8069", "database": "db",
                 "username": "a", "api_key": "supersecretkey123"})
        status, body = dispatch(self.svc, None, "adm", "GET",
            f"/api/platform/workspaces/{self.ws}/providers",
            {"X-User-Id": self.user}, b"")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["providers"]), 7)
    def test_front_page_download_and_no_pricing(self):
        html = open("web/static/index.html").read()
        self.assertIn("Download Tally connector</a>", html)  # neutral: served artefact may be dev .zip, named on /connector
        self.assertIn("Tally on cloud?", open("web/static/connector.html").read())
        self.assertNotIn("Pricing — credits only", html)
        self.assertIn("100 free starter credits", html)
if __name__ == "__main__":
    unittest.main()
