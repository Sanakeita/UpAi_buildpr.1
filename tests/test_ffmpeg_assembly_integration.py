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

def has_h264_encoder() -> bool:
    if not FFMPEG or not FFPROBE:
        return False
    try:
        result = subprocess.run(
            [FFMPEG, '-hide_banner', '-encoders'],
            check=True,
            capture_output=True,
            text=True,
        )
        return 'libx264' in result.stdout
    except (OSError, subprocess.SubprocessError):
        return False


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


if __name__ == '__main__':
    unittest.main()
