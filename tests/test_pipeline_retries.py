from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from backend.pipeline import _poll_with_retry
from backend.providers.base import ProviderError, RemoteStatus


class PipelinePollRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_poll_error_retries_the_same_remote_task(self):
        calls = []

        async def poll(remote_id: str) -> RemoteStatus:
            calls.append(remote_id)
            if len(calls) == 1:
                raise ProviderError("Temporary status outage", "unknown")
            return RemoteStatus("running", 38)

        with patch("backend.pipeline.asyncio.sleep", new=AsyncMock()) as sleep:
            result = await _poll_with_retry(poll, "remote-task-1")

        self.assertEqual(result.state, "running")
        self.assertEqual(calls, ["remote-task-1", "remote-task-1"])
        self.assertEqual(sleep.await_count, 1)

    async def test_definitive_provider_failure_is_not_retried(self):
        calls = []

        async def poll(remote_id: str) -> RemoteStatus:
            calls.append(remote_id)
            raise ProviderError("Task failed", "failed")

        with patch("backend.pipeline.asyncio.sleep", new=AsyncMock()) as sleep:
            with self.assertRaisesRegex(ProviderError, "Task failed"):
                await _poll_with_retry(poll, "remote-task-2")

        self.assertEqual(calls, ["remote-task-2"])
        sleep.assert_not_awaited()

    async def test_unknown_poll_error_stops_after_bounded_retries(self):
        calls = []

        async def poll(remote_id: str) -> RemoteStatus:
            calls.append(remote_id)
            raise ProviderError("Temporary status outage", "unknown")

        with patch("backend.pipeline.asyncio.sleep", new=AsyncMock()) as sleep:
            with self.assertRaisesRegex(ProviderError, "Temporary status outage"):
                await _poll_with_retry(poll, "remote-task-3")

        self.assertEqual(calls, ["remote-task-3"] * 3)
        self.assertEqual(sleep.await_count, 2)


if __name__ == "__main__":
    unittest.main()
