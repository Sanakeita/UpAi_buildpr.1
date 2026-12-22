import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from backend.schemas import StoryboardRequest
from backend.storyboard import (
    StoryboardBlocked,
    StoryboardProviderError,
    StoryboardUnavailable,
    _schema,
    generate_storyboard,
    parse_storyboard_response,
)


def shot(title: str = "Arrivée") -> dict:
    return {
        "act": "Acte 1",
        "sequence": "Séquence 1",
        "scene": "Scène 1",
        "title": title,
        "prompt": "Une personne entre dans un atelier à la lumière du matin.",
        "camera": "Plan large fixe",
        "dialogue": "",
        "duration": 5,
        "characters": "Une personne",
        "notes": "",
    }


def response(shots: list[dict] | None = None, *, flagged: bool = False) -> dict:
    return {
        "status": "completed",
        "moderation": {
            "input": {"type": "moderation_result", "flagged": flagged},
            "output": {"type": "moderation_result", "flagged": False},
        },
        "output": [
            {
                "type": "message",
                "content": [
                    {"type": "output_text", "text": json.dumps({"shots": shots or [shot(), shot("Découverte")]})}
                ],
            }
        ],
    }


class FakeResponse:
    status_code = 200

    def json(self):
        return response()


class FakeClient:
    calls: list[dict] = []

    def __init__(self, **_kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def post(self, url, *, headers, json):
        self.calls.append({"url": url, "headers": headers, "body": json})
        return FakeResponse()


class StoryboardParsingTests(unittest.TestCase):
    def test_dynamic_json_schema_caps_shot_count(self):
        self.assertEqual(_schema(4)["properties"]["shots"]["maxItems"], 4)

    def test_parses_completed_moderated_storyboard(self):
        result = parse_storyboard_response(response(), 6)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["act"], "Acte 1")
        self.assertEqual(result[1]["duration"], 5)

    def test_rejects_flagged_input(self):
        with self.assertRaises(StoryboardBlocked):
            parse_storyboard_response(response(flagged=True), 6)

    def test_fails_closed_when_moderation_is_missing(self):
        payload = response()
        payload.pop("moderation")
        with self.assertRaises(StoryboardProviderError):
            parse_storyboard_response(payload, 6)

    def test_rejects_too_many_or_invalid_duration_shots(self):
        with self.assertRaises(StoryboardProviderError):
            parse_storyboard_response(response([shot("A"), shot("B"), shot("C")]), 2)
        invalid = [shot("A"), shot("B")]
        invalid[1]["duration"] = 60
        with self.assertRaises(StoryboardProviderError):
            parse_storyboard_response(response(invalid), 6)


class StoryboardRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_openai_key_does_not_simulate_storyboard(self):
        with patch(
            "backend.storyboard.settings",
            SimpleNamespace(openai_api_key="", storyboard_model="gpt-6.3-astra"),
        ):
            with self.assertRaises(StoryboardUnavailable):
                await generate_storyboard(
                    StoryboardRequest(project_id="p", script="A " * 20, language="fr", max_shots=4)
                )

    async def test_sends_owned_script_to_moderated_responses_api(self):
        FakeClient.calls.clear()
        moderator = AsyncMock()
        with patch(
            "backend.storyboard.settings",
            SimpleNamespace(openai_api_key="server-key", storyboard_model="gpt-6.3-astra"),
        ), patch("backend.storyboard.moderate_text", moderator), patch(
            "backend.storyboard.httpx.AsyncClient", FakeClient
        ):
            result = await generate_storyboard(
                StoryboardRequest(
                    project_id="p",
                    script="Une histoire assez longue pour composer un storyboard vidéo.",
                    continuity="Même personnage et palette froide.",
                    language="fr",
                    max_shots=4,
                )
            )
        self.assertEqual(len(result), 2)
        self.assertEqual(moderator.await_count, 2)
        call = FakeClient.calls[0]
        self.assertEqual(call["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(call["headers"]["Authorization"], "Bearer server-key")
        self.assertFalse(call["body"]["store"])
        self.assertEqual(call["body"]["moderation"]["model"], "omni-moderation-latest")
        self.assertEqual(call["body"]["text"]["format"]["schema"]["properties"]["shots"]["maxItems"], 4)


if __name__ == "__main__":
    unittest.main()
