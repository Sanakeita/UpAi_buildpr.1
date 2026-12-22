import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from backend import music, tts, voicestudio
from backend.schemas import AudioRequest


class FakeVoiceStudioClient:
    calls = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        if url.endswith("/profiles"):
            return httpx.Response(201, json={"id": "a1b2c3d4"})
        if url.endswith("/api/music/generate") or url.endswith("/api/sfx/generate"):
            return httpx.Response(200, json={"audio_url": "/audio/generated.wav"})
        if url.endswith("/generate"):
            return httpx.Response(200, content=b"voice-bytes", headers={"content-type": "audio/wav"})
        return httpx.Response(404)

    async def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return httpx.Response(
            200,
            content=b"audio-bytes",
            headers={"content-type": "audio/wav"},
            request=httpx.Request("GET", url),
        )


class VoiceStudioAdapterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FakeVoiceStudioClient.calls = []
        self.settings = SimpleNamespace(
            voicestudio_url="http://voice.example",
            omnivoice_api_key="unit-test-key",
        )

    async def test_music_and_sfx_use_documented_routes_and_audio_urls(self):
        music_request = AudioRequest(request_key="music-test-1", kind="music", text="Calm piano", duration=12, tone="quiet")
        sfx_request = AudioRequest(request_key="sfx-test-01", kind="sfx", text="Rain on a roof", duration=4)
        with patch.object(music, "settings", self.settings), patch.object(music.httpx, "AsyncClient", FakeVoiceStudioClient):
            music_bytes, music_mime = await music.generate_music(music_request)
            sfx_bytes, sfx_mime = await music.generate_sfx(sfx_request)

        posts = [(url, options) for method, url, options in FakeVoiceStudioClient.calls if method == "POST"]
        self.assertEqual(posts[0][0], "http://voice.example/api/music/generate")
        self.assertEqual(posts[0][1]["json"], {
            "prompt": "Calm piano", "lyrics": "", "duration": 12,
            "direction": {"mood": "quiet"},
        })
        self.assertEqual(posts[1][0], "http://voice.example/api/sfx/generate")
        self.assertEqual(posts[1][1]["json"], {"prompt": "Rain on a roof", "duration": 4})
        self.assertEqual([call[1] for call in FakeVoiceStudioClient.calls if call[0] == "GET"], [
            "http://voice.example/audio/generated.wav", "http://voice.example/audio/generated.wav",
        ])
        self.assertEqual((music_bytes, music_mime), (b"audio-bytes", "audio/wav"))
        self.assertEqual((sfx_bytes, sfx_mime), (b"audio-bytes", "audio/wav"))

    async def test_voice_request_posts_multipart_to_generate_route(self):
        request = AudioRequest(request_key="voice-test-01", kind="voice", text="Bonjour UPAI", language="fr")
        with patch.object(tts, "settings", self.settings), patch.object(tts.httpx, "AsyncClient", FakeVoiceStudioClient):
            content, mime = await tts.generate_voice(request)

        method, url, options = FakeVoiceStudioClient.calls[0]
        self.assertEqual((method, url), ("POST", "http://voice.example/generate"))
        self.assertEqual(options["data"]["language"], "French")
        self.assertEqual(options["data"]["text"], "Bonjour UPAI")
        self.assertIsNone(options["files"])
        self.assertEqual((content, mime), (b"voice-bytes", "audio/wav"))

    async def test_voice_clone_sends_reference_audio_and_transcript(self):
        request = AudioRequest(
            request_key="clone-test-01",
            kind="clone",
            text="Bonjour UPAI",
            reference_media_id="media-reference-0001",
            reference_text="Bonjour, ceci est un échantillon.",
            consent_confirmed=True,
        )
        with patch.object(tts, "settings", self.settings), patch.object(tts.httpx, "AsyncClient", FakeVoiceStudioClient):
            content, mime = await tts.generate_voice(request, sample=(b"reference-bytes", "audio/wav"))

        _, url, options = FakeVoiceStudioClient.calls[0]
        self.assertEqual(url, "http://voice.example/generate")
        self.assertEqual(options["data"]["ref_text"], "Bonjour, ceci est un échantillon.")
        self.assertEqual(options["files"]["ref_audio"][1:], (b"reference-bytes", "audio/wav"))
        self.assertEqual((content, mime), (b"voice-bytes", "audio/wav"))

    async def test_voice_profile_id_matches_voicestudio_contract(self):
        with patch.object(voicestudio, "settings", self.settings), patch.object(voicestudio.httpx, "AsyncClient", FakeVoiceStudioClient):
            profile_id = await voicestudio.create_profile("Voix UPAI", "design", prompt="Voix calme et posée")

        method, url, options = FakeVoiceStudioClient.calls[0]
        self.assertEqual((method, url), ("POST", "http://voice.example/profiles"))
        self.assertEqual(options["data"]["name"], "Voix UPAI")
        self.assertEqual(options["data"]["kind"], "design")
        self.assertEqual(profile_id, "a1b2c3d4")

    async def test_clone_profile_sends_owner_provided_sample_and_transcript(self):
        with patch.object(voicestudio, "settings", self.settings), patch.object(voicestudio.httpx, "AsyncClient", FakeVoiceStudioClient):
            profile_id = await voicestudio.create_profile(
                "Voix UPAI",
                "clone",
                sample=(b"reference-bytes", "audio/wav"),
                reference_text="Bonjour, ceci est un échantillon.",
            )

        _, url, options = FakeVoiceStudioClient.calls[0]
        self.assertEqual(url, "http://voice.example/profiles")
        self.assertEqual(options["data"]["ref_text"], "Bonjour, ceci est un échantillon.")
        self.assertEqual(options["files"]["ref_audio"][1:], (b"reference-bytes", "audio/wav"))
        self.assertEqual(profile_id, "a1b2c3d4")


if __name__ == "__main__":
    unittest.main()
