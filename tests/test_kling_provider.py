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
            settings.kling_image_model = 'kling-4.0'
            return KlingProvider()

    async def test_legacy_motion_brush_uses_v1_masks_and_bottom_left_points(self):
        client = _Client()
        with patch('backend.providers.kling.settings') as settings:
            settings.kling_api_key = 'unit-test-key'
            settings.kling_base_url = 'https://api-singapore.klingai.com'
            settings.kling_image_model = 'kling-v1'
            provider = KlingProvider()
            with patch('backend.providers.kling.httpx.AsyncClient', return_value=client):
                task = await provider.submit(self.request(
                    'image-to-video',
                    duration=5,
                    start_image_url='https://media.example/start.jpg',
                    dynamic_mask_url='https://media.example/dynamic.png',
                    static_mask_url='https://media.example/static.png',
                    motion_source_width=1000,
                    motion_source_height=500,
                    seed=None,
                    motion_trajectory=[{'x': 0.1, 'y': 0.8}, {'x': 0.9, 'y': 0.2}],
                ))
        endpoint = client.post.await_args.args[0]
        body = client.post.await_args.kwargs['json']
        self.assertEqual(task.remote_id, 'kling-v1:kling-task-1')
        self.assertEqual(endpoint, 'https://api-singapore.klingai.com/v1/videos/image2video')
        self.assertEqual(body['model_name'], 'kling-v1')
        self.assertEqual(body['image'], 'https://media.example/start.jpg')
        self.assertEqual(body['duration'], '5')
        self.assertEqual(body['mode'], 'pro')
        self.assertEqual(body['dynamic_masks'], [{
            'mask': 'https://media.example/dynamic.png',
            'trajectories': [{'x': 100, 'y': 399}, {'x': 899, 'y': 100}],
        }])
        self.assertEqual(body['static_mask'], 'https://media.example/static.png')

    async def test_legacy_motion_brush_poll_uses_legacy_task_endpoint(self):
        class LegacyResponse(_Response):
            def json(self):
                return {'data': {
                    'task_status': 'succeed',
                    'task_result': {'videos': [{'url': 'https://media.example/result.mp4'}]},
                }}

        provider = self.provider()
        client = _Client()
        client.get = AsyncMock(return_value=LegacyResponse())
        with patch('backend.providers.kling.httpx.AsyncClient', return_value=client):
            status = await provider.poll('kling-v1:kling-task-1')
        self.assertEqual(client.get.await_args.args[0], 'https://api-singapore.klingai.com/v1/videos/image2video/kling-task-1')
        self.assertIsNone(client.get.await_args.kwargs['params'])
        self.assertEqual(status.state, 'completed')
        self.assertEqual(status.result_url, 'https://media.example/result.mp4')

    async def test_legacy_motion_brush_maps_720p_to_standard_mode(self):
        client = _Client()
        with patch('backend.providers.kling.settings') as settings:
            settings.kling_api_key = 'unit-test-key'
            settings.kling_base_url = 'https://api-singapore.klingai.com'
            settings.kling_image_model = 'kling-v1'
            provider = KlingProvider()
            with patch('backend.providers.kling.httpx.AsyncClient', return_value=client):
                await provider.submit(self.request(
                    'image-to-video',
                    duration=5,
                    resolution='720p',
                    start_image_url='https://media.example/start.jpg',
                    static_mask_url='https://media.example/static.png',
                    motion_source_width=1000,
                    motion_source_height=500,
                    seed=None,
                ))
        self.assertEqual(client.post.await_args.kwargs['json']['mode'], 'std')

    async def test_legacy_motion_brush_rejects_unsupported_seed(self):
        with patch('backend.providers.kling.settings') as settings:
            settings.kling_api_key = 'unit-test-key'
            settings.kling_base_url = 'https://api-singapore.klingai.com'
            settings.kling_image_model = 'kling-v1'
            provider = KlingProvider()
            with self.assertRaises(ProviderError):
                await provider.submit(self.request(
                    'image-to-video',
                    duration=5,
                    start_image_url='https://media.example/start.jpg',
                    static_mask_url='https://media.example/static.png',
                    motion_source_width=1000,
                    motion_source_height=500,
                    seed=None,
                ))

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
