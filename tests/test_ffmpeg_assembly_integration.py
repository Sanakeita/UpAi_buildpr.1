import asyncio
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from backend.ffmpeg_assembly import assemble, probe_video_duration

FFMPEG = shutil.which('ffmpeg')
FFPROBE = shutil.which('ffprobe')

def has_encoder(encoder: str) -> bool:
    if not FFMPEG or not FFPROBE:
        return False
    try:
        result = subprocess.run(
            [FFMPEG, '-hide_banner', '-encoders'],
            check=True,
            capture_output=True,
            text=True,
        )
        return encoder in result.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def has_h264_encoder() -> bool:
    return has_encoder('libx264')


@unittest.skipUnless(has_h264_encoder(), 'FFmpeg with libx264 and FFprobe are required')
class FFmpegAssemblyIntegrationTests(unittest.TestCase):
    def test_repeated_video_segments_mix_audio_and_write_playable_mp4(self):
        with tempfile.TemporaryDirectory(prefix='upai-assembly-test-') as raw:
            work = Path(raw)
            source = work / 'source.mp4'
            music = work / 'music.wav'
            output = work / 'assembled.mp4'
            subprocess.run(
                [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
                 '-i', 'color=c=red:s=320x180:r=24:d=2', '-c:v', 'libx264',
                 '-pix_fmt', 'yuv420p', str(source)],
                check=True,
            )
            subprocess.run(
                [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
                 '-i', 'sine=frequency=440:duration=2', '-c:a', 'pcm_s16le', str(music)],
                check=True,
            )
            clips = [
                {'path': source, 'track': 'video', 'start': 0, 'duration': 1,
                 'offset': 0, 'volume': 1, 'transition': 'cut'},
                {'path': source, 'track': 'video', 'start': 1, 'duration': 1,
                 'offset': 1, 'volume': 1, 'transition': 'fade'},
                {'path': music, 'track': 'music', 'start': 0, 'duration': 2,
                 'offset': 0, 'volume': 0.35, 'transition': 'cut'},
            ]
            result = asyncio.run(assemble(
                clips, output, width=320, height=180, fps=24,
                bitrate='1M', export_format='mp4',
            ))
            duration = asyncio.run(probe_video_duration(result.read_bytes(), result.name))
            metadata = json.loads(subprocess.check_output(
                [FFPROBE, '-v', 'error', '-show_entries', 'stream=codec_type,codec_name',
                 '-of', 'json', str(result)],
                text=True,
            ))
            stream_types = {stream['codec_type'] for stream in metadata['streams']}
            self.assertLess(abs(duration - 2), 0.15)
            self.assertTrue({'video', 'audio'}.issubset(stream_types))
            self.assertGreater(result.stat().st_size, 0)

    def test_still_image_track_remains_visible_for_the_clip_duration(self):
        with tempfile.TemporaryDirectory(prefix='upai-still-test-') as raw:
            work = Path(raw)
            image = work / 'red.png'
            output = work / 'still.mp4'
            subprocess.run(
                [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
                 '-i', 'color=c=red:s=320x180', '-frames:v', '1', str(image)],
                check=True,
            )
            result = asyncio.run(assemble(
                [{'path': image, 'mime_type': 'image/png', 'track': 'video',
                  'start': 0, 'duration': 2, 'offset': 0, 'volume': 1,
                  'transition': 'cut'}],
                output, width=320, height=180, fps=24,
                bitrate='1M', export_format='mp4',
            ))
            duration = asyncio.run(probe_video_duration(result.read_bytes(), result.name))
            frame = subprocess.run(
                [FFMPEG, '-hide_banner', '-loglevel', 'error', '-ss', '1.5', '-i', str(result),
                 '-frames:v', '1', '-vf', 'scale=1:1:flags=neighbor', '-pix_fmt', 'rgb24',
                 '-f', 'rawvideo', 'pipe:1'],
                check=True, capture_output=True,
            ).stdout
            self.assertLess(abs(duration - 2), 0.15)
            self.assertEqual(len(frame), 3)
            self.assertGreater(frame[0], frame[1] + 80)
            self.assertGreater(frame[0], frame[2] + 80)


    @staticmethod
    def _make_source(work: Path) -> Path:
        source = work / 'source.mp4'
        subprocess.run(
            [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
             '-i', 'color=c=blue:s=160x90:r=12:d=1', '-c:v', 'libx264',
             '-pix_fmt', 'yuv420p', str(source)],
            check=True,
        )
        return source

    @unittest.skipUnless(has_encoder('libvpx-vp9'), 'FFmpeg with libvpx-vp9 is required')
    def test_webm_export_uses_vp9_and_requested_bitrate(self):
        with tempfile.TemporaryDirectory(prefix='upai-webm-test-') as raw:
            work = Path(raw)
            source = self._make_source(work)
            output = asyncio.run(assemble(
                [{'path': source, 'track': 'video', 'start': 0, 'duration': 1,
                  'offset': 0, 'volume': 1, 'transition': 'cut'}],
                work / 'export.webm', width=160, height=90, fps=12,
                bitrate='8M', export_format='webm',
            ))
            metadata = json.loads(subprocess.check_output(
                [FFPROBE, '-v', 'error', '-show_entries', 'stream=codec_type,codec_name',
                 '-of', 'json', str(output)], text=True,
            ))
            videos = [stream for stream in metadata['streams'] if stream['codec_type'] == 'video']
            self.assertEqual(videos[0]['codec_name'], 'vp9')
            self.assertGreater(output.stat().st_size, 0)

    @unittest.skipUnless(has_encoder('gif'), 'FFmpeg with GIF encoder is required')
    def test_gif_export_writes_playable_gif(self):
        with tempfile.TemporaryDirectory(prefix='upai-gif-test-') as raw:
            work = Path(raw)
            source = self._make_source(work)
            output = asyncio.run(assemble(
                [{'path': source, 'track': 'video', 'start': 0, 'duration': 1,
                  'offset': 0, 'volume': 1, 'transition': 'cut'}],
                work / 'export.gif', width=160, height=90, fps=12,
                bitrate='16M', export_format='gif',
            ))
            metadata = json.loads(subprocess.check_output(
                [FFPROBE, '-v', 'error', '-show_entries', 'stream=codec_type,codec_name',
                 '-of', 'json', str(output)], text=True,
            ))
            videos = [stream for stream in metadata['streams'] if stream['codec_type'] == 'video']
            self.assertEqual(videos[0]['codec_name'], 'gif')
            self.assertGreater(output.stat().st_size, 0)


if __name__ == '__main__':
    unittest.main()
