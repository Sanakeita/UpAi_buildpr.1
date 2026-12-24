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


class MotionBrushRequestTests(unittest.TestCase):
    def request(self, **overrides):
        request = {
            "request_key": "motion-brush-test",
            "mode": "image-to-video",
            "provider": "kling",
            "prompt": "A paper boat crosses the pond",
            "duration": 5,
            "start_media_id": "source-image-id",
            "dynamic_mask_media_id": "dynamic-mask-id",
            "motion_trajectory": [{"x": 0.1, "y": 0.8}, {"x": 0.8, "y": 0.2}],
            "motion_source_width": 1000,
            "motion_source_height": 600,
        }
        request.update(overrides)
        return request

    def test_dynamic_motion_brush_validates_and_keeps_normalized_path(self):
        request = GenerationRequest.model_validate(self.request())
        self.assertEqual(request.motion_trajectory[1].x, 0.8)

    def test_motion_brush_requires_five_seconds_and_trajectory(self):
        with self.assertRaises(ValidationError):
            GenerationRequest.model_validate(self.request(duration=10))
        with self.assertRaises(ValidationError):
            GenerationRequest.model_validate(self.request(resolution="4k"))
        with self.assertRaises(ValidationError):
            GenerationRequest.model_validate(self.request(motion_trajectory=[{"x": 0.1, "y": 0.8}]))

    def test_motion_brush_rejects_other_provider_and_reference_modes(self):
        with self.assertRaises(ValidationError):
            GenerationRequest.model_validate(self.request(provider="runway"))
        with self.assertRaises(ValidationError):
            GenerationRequest.model_validate(self.request(reference_media_ids=["reference-id"]))

    def test_static_brush_does_not_require_trajectory(self):
        request = GenerationRequest.model_validate(self.request(
            dynamic_mask_media_id=None,
            static_mask_media_id="static-mask-id",
            motion_trajectory=[],
        ))
        self.assertEqual(request.static_mask_media_id, "static-mask-id")


if __name__ == "__main__":
    unittest.main()
