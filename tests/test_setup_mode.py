from dataclasses import replace
import unittest
from unittest.mock import patch

import httpx

from backend import auth, main


class SetupModeTests(unittest.IsolatedAsyncioTestCase):
    async def test_server_starts_in_setup_mode_without_cloud_credentials(self):
        empty_settings = replace(
            main.settings,
            supabase_url="",
            supabase_anon_key="",
            supabase_service_role_key="",
            database_url="",
        )
        with patch.object(main, "settings", empty_settings), patch.object(auth, "settings", empty_settings):
            async with main.app.router.lifespan_context(main.app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=main.app),
                    base_url="http://test",
                ) as client:
                    health = await client.get("/api/health")
                    config = await client.get("/api/config")
                    landing = await client.get("/")
                    private = await client.get("/api/credits")

        self.assertEqual(health.status_code, 200)
        self.assertEqual(
            health.json(),
            {"app": "UPAI", "status": "setup_required", "cloud_configured": False},
        )
        self.assertEqual(config.status_code, 200)
        self.assertFalse(config.json()["cloud_configured"])
        self.assertEqual(landing.status_code, 200)
        self.assertIn("UPAI", landing.text)
        self.assertEqual(private.status_code, 503)
        self.assertIn("UPAI_DATABASE_URL", private.json()["detail"])
