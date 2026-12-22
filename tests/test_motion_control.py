from __future__ import annotations

import unittest
from unittest.mock import patch

from pydantic import ValidationError

from backend.main import _video_cost
from backend.schemas import GenerationRequest


class MotionControlRequestTests(unittest.TestCase):
    def request(self, **overrides):
        request = {
            "request_key": "motion-control-test",
            "mode": "motion-control",
            "provider": "kling",
            "prompt": "A character performs a controlled turn",
            "source_media_id": "motion-video-id",
            "start_media_id": "character-image-id",
            "character_orientation": "image",
        }
        request.update(overrides)
        return request

    def test_requires_character_image_and_motion_video(self):
        with self.assertRaises(ValidationError):
            GenerationRequest.model_validate(self.request(start_media_id=None))
        with self.assertRaises(ValidationError):
            GenerationRequest.model_validate(self.request(source_media_id=None))

    def test_only_kling_accepts_motion_control(self):
        with self.assertRaises(ValidationError):
            GenerationRequest.model_validate(self.request(provider="runway"))

    def test_prompt_and_exclusions_share_motion_control_limit(self):
        with self.assertRaises(ValidationError):
            GenerationRequest.model_validate(self.request(prompt="a" * 1500, negative_prompt="b" * 701))

    def test_motion_control_cost_uses_reference_video_duration(self):
        request = GenerationRequest.model_validate(self.request(variants=2))
        with patch("backend.main.settings") as settings:
            settings.video_credit_cost_per_5s = 5
            self.assertEqual(_video_cost(request, source_duration_seconds=11), 30)


if __name__ == "__main__":
    unittest.main()
