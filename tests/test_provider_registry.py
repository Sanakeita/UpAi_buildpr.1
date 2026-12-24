from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.providers.registry import capabilities


class ProviderRegistryTests(unittest.TestCase):
    def test_motion_brush_requires_kling_v1_key_and_signed_media(self):
        with patch("backend.providers.registry.settings") as settings:
            settings.kling_api_key = "test-key"
            settings.kling_image_model = "kling-v1"
            settings.public_url = "https://studio.example"
            settings.media_signing_key = "x" * 40
            available = capabilities()["kling"]
            self.assertTrue(available["movement_mask"])
            self.assertEqual(available["movement_mask_duration"], 5)
            self.assertFalse(available["mode_parameter_support"]["image-to-video"]["seed"])

            settings.kling_image_model = "kling-4.0"
            unavailable = capabilities()["kling"]
            self.assertFalse(unavailable["movement_mask"])

            settings.kling_image_model = "kling-v1"
            settings.media_signing_key = ""
            unavailable = capabilities()["kling"]
            self.assertFalse(unavailable["movement_mask"])


if __name__ == "__main__":
    unittest.main()
