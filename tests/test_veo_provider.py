from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from backend.providers.base import ProviderError
from backend.providers.veo import VeoProvider


class _Response:
    status_code = 200

    def json(self):
        return {'name': 'projects/p/locations/us-central1/operations/op-1'}


class _Client:
    def __init__(self):
        self.post = AsyncMock(return_value=_Response())

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


class VeoProviderTests(unittest.IsolatedAsyncioTestCase):
    def setup_provider(self):
        provider = VeoProvider()
        provider._token = AsyncMock(return_value='unit-test-token')
        return provider

    async def test_5_second_text_request_uses_supported_6_second_model_output(self):
        with patch('backend.providers.veo.settings') as settings:
            settings.google_project_id = 'project-id'
            settings.google_location = 'us-central1'
            settings.google_output_uri = 'gs://upai-private/output/'
            provider = self.setup_provider()
            client = _Client()
            with patch('backend.providers.veo.httpx.AsyncClient', return_value=client):
                task = await provider.submit({
                    'mode': 'text-to-video', 'model_quality': 'high', 'duration': 5,
                    'resolution': '4k', 'aspect_ratio': '16:9', 'variants': 2,
                    'prompt': 'A quiet studio', 'negative_prompt': 'No text', 'seed': 73,
                })
        request = client.post.await_args.kwargs['json']
        self.assertTrue(task.remote_id.startswith('veo-3.1-generate-001|'))
        self.assertEqual(request['parameters']['durationSeconds'], 6)
        self.assertEqual(request['parameters']['sampleCount'], 2)
        self.assertEqual(request['parameters']['resolution'], '4k')
        self.assertEqual(request['parameters']['seed'], 73)

    async def test_reference_mode_uses_eight_seconds_and_rejects_fourth_asset(self):
        with patch('backend.providers.veo.settings') as settings:
            settings.google_project_id = 'project-id'
            settings.google_location = 'us-central1'
            settings.google_output_uri = 'gs://upai-private/output/'
            provider = self.setup_provider()
            provider._image_input = AsyncMock(return_value={
                'mimeType': 'image/jpeg', 'bytesBase64Encoded': 'dGVzdA=='
            })
            client = _Client()
            with patch('backend.providers.veo.httpx.AsyncClient', return_value=client):
                task = await provider.submit({
                    'mode': 'references', 'model_quality': 'high', 'duration': 5,
                    'resolution': '1080p', 'aspect_ratio': '16:9', 'variants': 1,
                    'prompt': 'Keep the subject consistent',
                    'reference_urls': ['https://media.example/a.jpg', 'https://media.example/b.jpg'],
                })
                request = client.post.await_args.kwargs['json']
                self.assertTrue(task.remote_id.startswith('veo-3.1-generate-001|'))
                self.assertEqual(request['parameters']['durationSeconds'], 8)
                self.assertEqual(len(request['instances'][0]['referenceImages']), 2)
                with self.assertRaisesRegex(ProviderError, '1 à 3 images'):
                    await provider.submit({
                        'mode': 'references', 'model_quality': 'high', 'duration': 5,
                        'resolution': '1080p', 'aspect_ratio': '16:9', 'variants': 1,
                        'prompt': 'Keep the subject consistent',
                        'reference_urls': [
                            'https://media.example/a.jpg', 'https://media.example/b.jpg',
                            'https://media.example/c.jpg', 'https://media.example/d.jpg',
                        ],
                    })


if __name__ == '__main__':
    unittest.main()
