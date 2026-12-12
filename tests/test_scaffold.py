import unittest
from unittest.mock import patch

from mcp_connectors.browser import BrowserRuntime
from mcp_connectors.config import Settings
from mcp_connectors.connectors import create_connectors


class SettingsTests(unittest.TestCase):
    def test_visible_is_default(self):
        with patch.dict("os.environ", {}, clear=True):
            settings = Settings.from_env()
            self.assertFalse(settings.headless)
            self.assertEqual(settings.browser_channel, "chrome")
            self.assertEqual(settings.profile_dir.name, "chrome")

    def test_invalid_configuration_fails(self):
        for env in ({"MCP_HEADLESS": "maybe"}, {"MCP_BROWSER_TIMEOUT_MS": "0"},
                    {"MCP_VERIFICATION_TIMEOUT_SECONDS": "601"}, {"MCP_BROWSER_CHANNEL": "unknown"}):
            with self.subTest(env=env), patch.dict("os.environ", env, clear=True):
                with self.assertRaises(ValueError):
                    Settings.from_env()


class ConnectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_registry_is_lazy_and_invalid_urls_do_not_launch_browser(self):
        browser = BrowserRuntime(Settings(headless=True))
        try:
            registry = create_connectors(browser)
            self.assertEqual(set(registry), {"cvbankas", "cvonline", "autogidas", "cvmarket", "autoplius", "ss",
                                             "otomoto", "autoscout24"})
            self.assertFalse(browser.started)
            for adapter in registry.values():
                self.assertEqual(adapter.describe()["status"], "implemented")
                result = await adapter.get_listing("http://127.0.0.1/private")
                self.assertEqual(result.status, "invalid_url")
            self.assertFalse(browser.started)
        finally:
            await browser.close()

    async def test_browser_recovers_after_operation_failure(self):
        browser = BrowserRuntime(Settings(headless=True))
        try:
            with self.assertRaisesRegex(RuntimeError, "test failure"):
                async with browser.page(offline=True):
                    raise RuntimeError("test failure")
            result = await browser.check()
            self.assertEqual(result["javascript"], "rendered")
        finally:
            await browser.close()
        self.assertFalse(browser.started)


if __name__ == "__main__":
    unittest.main()
