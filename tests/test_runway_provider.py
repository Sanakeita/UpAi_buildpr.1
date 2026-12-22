from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from backend.lipsync import runway_act_two_payload
from backend.providers.base import ProviderError
from backend.providers.runway import RunwayProvider


class RunwayPayloadTests(unittest.TestCase):
    def test_act_two_requires_supported_source_duration(self):
        request = {
            "character_media_url": "https://upai.example/character.png",
            "source_video_url": "https://upai.example/performance.mp4",
            "character_media_type": "image",
            "source_duration_seconds": 2.9,
        }
        with self.assertRaises(ProviderError):
            runway_act_two_payload(request)

    def test_act_two_uses_documented_character_performance_contract(self):
        payload = runway_act_two_payload({
            "character_media_url": "https://upai.example/character.png",
            "source_video_url": "https://upai.example/performance.mp4",
            "character_media_type": "image",
            "source_duration_seconds": 8,
            "aspect_ratio": "16:9",
            "body_control": True,
            "motion_strength": 50,
            "seed": 123,
        })
        self.assertEqual(payload["model"], "act_two")
        self.assertEqual(payload["character"], {"type": "image", "uri": "https://upai.example/character.png"})
        self.assertEqual(payload["reference"], {"type": "video", "uri": "https://upai.example/performance.mp4"})
        self.assertEqual(payload["ratio"], "1280:720")
        self.assertTrue(payload["bodyControl"])
        self.assertEqual(payload["seed"], 123)


class RunwayRequestTests(unittest.IsolatedAsyncioTestCase):
    def provider(self):
        with patch("backend.providers.runway.settings") as settings:
            settings.runway_api_key = "unit-test-key"
            settings.runway_base_url = "https://api.dev.runwayml.com/v1"
            settings.runway_version = "2024-11-06"
            return RunwayProvider()

    async def test_video_edit_omits_ratio_and_follows_input_duration(self):
        provider = self.provider()
        provider._post_task = AsyncMock()
        await provider.submit({
            "mode": "video-edit", "model_quality": "high", "duration": 10,
            "resolution": "1080p", "aspect_ratio": "16:9", "prompt": "Change the set",
            "negative_prompt": "", "camera": "static", "framing": "wide",
            "depth_of_field": 0.5, "focal_length": 50, "motion_strength": 50,
            "source_video_url": "https://upai.example/source.mp4", "reference_urls": [],
        })
        endpoint, body, _ = provider._post_task.await_args.args
        self.assertEqual(endpoint, "video_to_video")
        self.assertEqual(body["mode"], "edit")
        self.assertEqual(body["duration"], "auto")
        self.assertNotIn("ratio", body)

    async def test_avatar_uses_runway_preset_and_selected_voice(self):
        provider = self.provider()
        provider._post_task = AsyncMock()
        await provider.submit_avatar_video({
            "avatar_preset": "influencer", "voice_preset": "clara", "script": "Bonjour.",
        })
        endpoint, body, _ = provider._post_task.await_args.args
        self.assertEqual(endpoint, "avatar_videos")
        self.assertEqual(body["model"], "gwm1_avatars")
        self.assertEqual(body["avatar"], {"type": "runway-preset", "presetId": "influencer"})
        self.assertEqual(body["speech"]["voice"], {"type": "preset", "presetId": "clara"})


if __name__ == "__main__":
    unittest.main()
