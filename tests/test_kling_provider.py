from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from backend.providers.base import ProviderError
from backend.providers.kling import KlingProvider


class _Response:
    status_code = 200
    headers = {'content-type': 'video/mp4'}
    content = b'video'

    def json(self):
        return {'data': {'task_id': 'kling-task-1'}}


class _Client:
    def __init__(self):
        self.post = AsyncMock(return_value=_Response())
        self.get = AsyncMock(return_value=_Response())

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


class KlingProviderTests(unittest.IsolatedAsyncioTestCase):
    def request(self, mode: str, **overrides):
        request = {
            'mode': mode,
            'prompt': 'A person walks through a station',
            'negative_prompt': 'No overlays',
            'duration': 15,
            'resolution': '1080p',
            'aspect_ratio': '16:9',
            'camera': 'dolly',
            'framing': 'wide',
            'focal_length': 50,
            'motion_strength': 60,
            'seed': 42,
        }
        request.update(overrides)
        return request

    def provider(self):
        with patch('backend.providers.kling.settings') as settings:
            settings.kling_api_key = 'unit-test-key'
            settings.kling_base_url = 'https://api-singapore.klingai.com'
            return KlingProvider()

    async def test_text_request_uses_kling_4_endpoint_and_parameters(self):
        provider = self.provider()
        client = _Client()
        with patch('backend.providers.kling.httpx.AsyncClient', return_value=client):
            task = await provider.submit(self.request('text-to-video'))
        endpoint = client.post.await_args.args[0]
        body = client.post.await_args.kwargs['json']
        self.assertEqual(task.remote_id, 'kling-task-1')
        self.assertEqual(endpoint, 'https://api-singapore.klingai.com/text-to-video/kling-4.0')
        self.assertEqual(body['settings'], {
            'duration': 15, 'resolution': '1080p', 'aspect_ratio': '16:9', 'seed': 42,
        })
        self.assertIn('Avoid: No overlays', body['prompt'])

    async def test_keyframes_keep_first_and_last_frame_roles(self):
        provider = self.provider()
        client = _Client()
        with patch('backend.providers.kling.httpx.AsyncClient', return_value=client):
            await provider.submit(self.request(
                'keyframes',
                start_image_url='https://media.example/start.jpg',
                end_image_url='https://media.example/end.jpg',
            ))
        endpoint = client.post.await_args.args[0]
        contents = client.post.await_args.kwargs['json']['contents']
        self.assertTrue(endpoint.endswith('/image-to-video/kling-4.0'))
        self.assertEqual([item['type'] for item in contents], ['prompt', 'first_frame', 'last_frame'])
        self.assertEqual(contents[1]['url'], 'https://media.example/start.jpg')
        self.assertEqual(contents[2]['url'], 'https://media.example/end.jpg')

    async def test_video_edit_uses_base_video_and_caps_reference_count(self):
        provider = self.provider()
        client = _Client()
        with patch('backend.providers.kling.httpx.AsyncClient', return_value=client):
            await provider.submit(self.request(
                'video-edit',
                source_video_url='https://media.example/source.mp4',
                reference_urls=['https://media.example/subject.jpg'],
            ))
        endpoint = client.post.await_args.args[0]
        body = client.post.await_args.kwargs['json']
        self.assertEqual(endpoint, 'https://api-singapore.klingai.com/omni-video/kling-4.0')
        self.assertEqual([item['type'] for item in body['contents']], ['prompt', 'base_video', 'refer_image'])
        self.assertIn('Edit @source_video', body['contents'][0]['text'])
        self.assertEqual(body['contents'][1]['url'], 'https://media.example/source.mp4')
        self.assertEqual(body['contents'][2]['url'], 'https://media.example/subject.jpg')
        self.assertEqual(KlingProvider.capabilities['mode_max_references']['video-edit']['high'], 14)

    async def test_motion_control_uses_kling_reference_image_and_motion_video_contract(self):
        provider = self.provider()
        client = _Client()
        with patch('backend.providers.kling.httpx.AsyncClient', return_value=client):
            await provider.submit(self.request(
                'motion-control',
                start_image_url='https://media.example/character.jpg',
                source_video_url='https://media.example/movement.mp4',
                source_duration_seconds=8.5,
                character_orientation='image',
                resolution='1080p',
            ))
        endpoint = client.post.await_args.args[0]
        body = client.post.await_args.kwargs['json']
        self.assertEqual(endpoint, 'https://api-singapore.klingai.com/motion-control/kling-3.0')
        self.assertEqual([item['type'] for item in body['contents']], ['prompt', 'image', 'video'])
        self.assertEqual(body['contents'][1]['url'], 'https://media.example/character.jpg')
        self.assertEqual(body['contents'][2]['url'], 'https://media.example/movement.mp4')
        self.assertEqual(body['settings'], {
            'character_orientation': 'image', 'resolution': '1080p', 'audio': 'off',
        })
        self.assertEqual(KlingProvider.capabilities['mode_duration_follows_input'], ['motion-control'])
        self.assertEqual(KlingProvider.capabilities['mode_variants']['motion-control'], [1])
        self.assertEqual(KlingProvider.capabilities['mode_fps']['motion-control'], [])

    async def test_motion_control_rejects_image_orientation_over_ten_seconds(self):
        provider = self.provider()
        request = self.request(
            'motion-control',
            start_image_url='https://media.example/character.jpg',
            source_video_url='https://media.example/movement.mp4',
            source_duration_seconds=10.1,
            character_orientation='image',
        )
        with self.assertRaises(ProviderError):
            await provider.submit(request)


if __name__ == '__main__':
    unittest.main()
