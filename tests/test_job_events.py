from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from backend import main


def event_job(state: str, progress: int) -> dict:
    return {
        "id": "job-1",
        "state": state,
        "progress": progress,
        "cost": 45,
        "error": None,
        "download_url": None,
        "results": [],
        "updated_at": f"{state}-{progress}",
    }


class JobEventTests(unittest.IsolatedAsyncioTestCase):
    async def test_sse_stream_emits_changes_and_stops_on_completion(self) -> None:
        # One owner check happens before creating the response. The stream then
        # reads each persisted state and omits an unchanged poll result.
        states = [
            event_job("queued", 0),
            event_job("queued", 0),
            event_job("running", 35),
            event_job("running", 35),
            event_job("completed", 100),
        ]

        with (
            patch("backend.main._owner_job", side_effect=states),
            patch("backend.main.asyncio.sleep", new=AsyncMock(return_value=None)),
        ):
            response = await main.job_events("job-1", "owner-1")
            events = [part.decode() if isinstance(part, bytes) else part async for part in response.body_iterator]

        self.assertEqual(len(events), 3)
        self.assertIn('"state": "queued"', events[0])
        self.assertIn('"progress": 35', events[1])
        self.assertIn('"state": "completed"', events[2])
        self.assertTrue(all(event.startswith("event: status\ndata: ") for event in events))

    async def test_sse_stream_checks_owner_before_opening(self) -> None:
        with patch("backend.main._owner_job", side_effect=HTTPException(404)):
            with self.assertRaises(HTTPException) as raised:
                await main.job_events("private-job", "other-user")

        self.assertEqual(raised.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
