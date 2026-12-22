from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from backend.pipeline import _video_segmented
from backend.providers.base import RemoteStatus, RemoteTask


class SegmentedVideoTests(unittest.IsolatedAsyncioTestCase):
    async def test_sixty_seconds_are_generated_as_two_clips_and_assembled(self):
        provider = SimpleNamespace(
            submit=AsyncMock(side_effect=[RemoteTask("remote-1"), RemoteTask("remote-2")]),
            poll=AsyncMock(return_value=RemoteStatus("completed", 100, "https://media.example/result.mp4")),
            download=AsyncMock(return_value=(b"clip-bytes", "video/mp4")),
        )
        assembled: dict[str, object] = {}

        async def assemble(clips, target: Path, **options):
            assembled["clips"] = clips
            assembled["options"] = options
            target.write_bytes(b"assembled-video")

        job = {"id": "job-1", "user_id": "user-1"}
        request = {
            "duration": 60,
            "provider": "kling",
            "resolution": "720p",
            "aspect_ratio": "16:9",
            "fps": 24,
            "prompt": "A camera pans across a quiet city street.",
            "negative_prompt": "",
            "variants": 1,
        }

        with (
            patch("backend.pipeline.asyncio.sleep", new=AsyncMock()),
            patch("backend.pipeline.credits.save_job_request"),
            patch("backend.pipeline.credits.settle"),
            patch("backend.pipeline.credits.claim_finalization", return_value=True),
            patch("backend.pipeline.credits.release_finalization", return_value=True),
            patch("backend.pipeline.store_working_segment", side_effect=lambda user, job_id, index, content: f"/tmp/upai-segment-{index}.mp4"),
            patch("backend.ffmpeg_assembly.assemble", new=AsyncMock(side_effect=assemble)),
            patch("backend.pipeline._commit") as commit,
        ):
            await _video_segmented(job, request, provider, {"durations": [5, 10, 15, 30]})

        self.assertEqual(provider.submit.await_count, 2)
        self.assertEqual([call.args[0]["duration"] for call in provider.submit.await_args_list], [30, 30])
        self.assertEqual([call.args[0]["variants"] for call in provider.submit.await_args_list], [1, 1])
        self.assertEqual([clip["start"] for clip in assembled["clips"]], [0, 30])
        self.assertEqual([clip["duration"] for clip in assembled["clips"]], [30, 30])
        commit.assert_called_once()
        self.assertEqual(commit.call_args.kwargs["duration_seconds"], 60)
        self.assertEqual(commit.call_args.args[2][0][2], b"assembled-video")


if __name__ == "__main__":
    unittest.main()
