import unittest

from backend.providers.base import ProviderError
from backend.providers.luma import LumaProvider


class LumaRay32RequestTests(unittest.TestCase):
    def request(self, mode: str, **overrides):
        value = {
            "mode": mode,
            "prompt": "A camera moves through a quiet studio",
            "negative_prompt": "No text",
            "duration": 5,
            "resolution": "720p",
            "aspect_ratio": "16:9",
        }
        value.update(overrides)
        return LumaProvider.build_request(value)

    def test_text_generation_uses_ray_32_agent_contract(self):
        body = self.request("text-to-video", duration=10)
        self.assertEqual(body["model"], "ray-3.2")
        self.assertEqual(body["type"], "video")
        self.assertEqual(body["video"]["duration"], "10s")
        self.assertEqual(body["prompt"], "A camera moves through a quiet studio\nAvoid: No text")

    def test_start_and_end_frames_use_video_options(self):
        body = self.request(
            "keyframes",
            start_image_url="https://media.example/start.jpg",
            end_image_url="https://media.example/end.jpg",
        )
        self.assertEqual(body["video"]["start_frame"], {"url": "https://media.example/start.jpg"})
        self.assertEqual(body["video"]["end_frame"], {"url": "https://media.example/end.jpg"})

    def test_multiple_references_are_evenly_spaced_keyframes(self):
        body = self.request(
            "references",
            duration=10,
            reference_urls=["https://media.example/a.jpg", "https://media.example/b.jpg", "https://media.example/c.jpg"],
        )
        self.assertEqual(body["video"]["keyframe_indexes"], [0, 120, 240])
        self.assertEqual(len(body["video"]["keyframes"]), 3)

    def test_video_edit_uses_current_source_contract(self):
        body = self.request(
            "video-to-video",
            source_video_url="https://media.example/source.mp4?token=signed",
            source_video_mime_type="video/mp4",
        )
        self.assertEqual(body["type"], "video_edit")
        self.assertEqual(body["source"]["media_type"], "video/mp4")
        self.assertTrue(body["video"]["edit"]["auto_controls"])

    def test_extend_requires_prior_luma_generation(self):
        body = self.request("extend", source_generation_id="48e752c2-a0b5-4ed9-93e2-a7eccd3de0a5")
        self.assertEqual(body["video"]["start_frame"]["generation_id"], "48e752c2-a0b5-4ed9-93e2-a7eccd3de0a5")
        with self.assertRaisesRegex(ProviderError, "déjà généré par Luma"):
            self.request("extend")

    def test_start_frame_rejects_ten_seconds(self):
        with self.assertRaisesRegex(ProviderError, "durée de 5 secondes"):
            self.request("image-to-video", duration=10, start_image_url="https://media.example/start.jpg")


if __name__ == "__main__":
    unittest.main()
