from __future__ import annotations

import asyncio
import json
import math
import mimetypes
import tempfile
from pathlib import Path

from .config import settings
from .providers.base import ProviderError


async def probe_video_duration(content: bytes, file_name: str) -> float:
    suffix = Path(file_name).suffix or ".video"
    with tempfile.TemporaryDirectory(prefix="upai-probe-") as directory:
        source = Path(directory) / ("source" + suffix)
        source.write_bytes(content)
        process = await asyncio.create_subprocess_exec(
            settings.ffprobe_path,
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "json",
            str(source),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await process.communicate()
    if process.returncode != 0:
        raise ProviderError("FFprobe n’a pas pu lire la durée de cette vidéo.", "failed")
    try:
        duration = float(json.loads(stdout).get("format", {}).get("duration"))
    except (ValueError, TypeError, AttributeError):
        raise ProviderError("La durée de cette vidéo n’a pas pu être mesurée.", "failed")
    if not math.isfinite(duration) or duration <= 0:
        raise ProviderError("La durée de cette vidéo n’a pas pu être mesurée.", "failed")
    return duration


async def trim_video(content: bytes, seconds: int) -> bytes:
    with tempfile.TemporaryDirectory(prefix="upai-trim-") as temp_dir:
        source = Path(temp_dir) / "source.mp4"
        output = Path(temp_dir) / "trimmed.mp4"
        source.write_bytes(content)
        command = [settings.ffmpeg_path, "-hide_banner", "-y", "-i", str(source), "-t", str(seconds), "-c:v", "libx264", "-c:a", "aac", "-movflags", "+faststart", str(output)]
        process = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        _, stderr = await process.communicate()
        if process.returncode != 0 or not output.is_file():
            raise ProviderError("Veo a terminé, mais FFmpeg n’a pas pu ajuster la durée demandée.", "unknown")
        return output.read_bytes()


async def prepare_veo_image(content: bytes, content_type: str) -> tuple[bytes, str]:
    """Return a JPEG or PNG image accepted by Veo, within its 20 MB input cap."""
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime in {"image/jpeg", "image/png"} and len(content) <= 20 * 1024 * 1024:
        return content, mime

    suffix = mimetypes.guess_extension(mime) or ".img"
    with tempfile.TemporaryDirectory(prefix="upai-veo-image-") as directory:
        source = Path(directory) / ("source" + suffix)
        output = Path(directory) / "veo-input.jpg"
        source.write_bytes(content)
        process = await asyncio.create_subprocess_exec(
            settings.ffmpeg_path,
            "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-i", str(source), "-frames:v", "1", "-c:v", "mjpeg", "-q:v", "3",
            str(output),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        await process.communicate()
        if process.returncode != 0 or not output.is_file():
            raise ProviderError("Veo accepte uniquement les images JPEG ou PNG. L’image de référence n’a pas pu être convertie.", "failed")
        converted = output.read_bytes()
    if len(converted) > 20 * 1024 * 1024:
        raise ProviderError("L’image de référence dépasse la limite de 20 Mo acceptée par Veo.", "failed")
    return converted, "image/jpeg"


async def prepare_veo_mask(content: bytes, content_type: str) -> tuple[bytes, str]:
    """Return a Veo mask image without discarding transparent mask pixels."""
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime in {"image/jpeg", "image/png"} and len(content) <= 20 * 1024 * 1024:
        return content, mime

    suffix = mimetypes.guess_extension(mime) or ".img"
    with tempfile.TemporaryDirectory(prefix="upai-veo-mask-") as directory:
        source = Path(directory) / ("source" + suffix)
        output = Path(directory) / "veo-mask.png"
        source.write_bytes(content)
        process = await asyncio.create_subprocess_exec(
            settings.ffmpeg_path,
            "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-i", str(source), "-frames:v", "1", "-c:v", "png",
            str(output),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        await process.communicate()
        if process.returncode != 0 or not output.is_file():
            raise ProviderError("L’image du masque Veo n’a pas pu être convertie en PNG.", "failed")
        converted = output.read_bytes()
    if len(converted) > 20 * 1024 * 1024:
        raise ProviderError("Le masque dépasse la limite de 20 Mo acceptée par Veo.", "failed")
    return converted, "image/png"


async def prepare_veo_video(content: bytes, content_type: str) -> tuple[bytes, str]:
    """Normalize a source clip to a Veo-supported MP4 when needed."""
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime == "video/mp4":
        return content, mime
    suffix = mimetypes.guess_extension(mime) or ".video"
    with tempfile.TemporaryDirectory(prefix="upai-veo-video-") as directory:
        source = Path(directory) / ("source" + suffix)
        output = Path(directory) / "veo-source.mp4"
        source.write_bytes(content)
        process = await asyncio.create_subprocess_exec(
            settings.ffmpeg_path,
            "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-i", str(source), "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-movflags", "+faststart", str(output),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        await process.communicate()
        if process.returncode != 0 or not output.is_file():
            raise ProviderError("La vidéo source n’a pas pu être convertie en MP4 pour Veo.", "failed")
        converted = output.read_bytes()
    if len(converted) > settings.max_upload_bytes:
        raise ProviderError("La vidéo convertie dépasse la limite d’import UPAI.", "failed")
    return converted, "video/mp4"


async def assemble(clips: list[dict], output: Path, *, width: int = 1920, height: int = 1080, fps: int = 24, bitrate: str = "16M", export_format: str = "mp4", watermark_logo: Path | None = None) -> Path:
    video_clips = [item for item in clips if item["track"] == "video"]
    audio_clips = [item for item in clips if item["track"] != "video"]
    if not video_clips:
        raise ValueError("Ajoutez au moins une vidéo au montage.")
    total = max(float(item["start"]) + float(item["duration"]) for item in clips)
    if total > 600:
        raise ValueError("La durée totale du montage dépasse 10 minutes.")
    if any(not Path(clip["path"]).is_file() for clip in clips):
        raise ValueError("Un fichier du montage est introuvable.")

    command = [settings.ffmpeg_path, "-hide_banner", "-y"]
    for clip in clips:
        path = Path(clip["path"]).resolve()
        mime = clip.get("mime_type") or mimetypes.guess_type(path.name)[0]
        still_image = mime in {"image/jpeg", "image/png", "image/bmp", "image/tiff"}
        if clip["track"] == "video" and still_image:
            command += ["-loop", "1", "-framerate", str(fps), "-i", str(path)]
        else:
            command += ["-i", str(path)]
    if watermark_logo:
        command += ["-loop", "1", "-i", str(watermark_logo.resolve())]
    filters = [f"color=c=black:s={width}x{height}:r={fps}:d={total:.3f}[base0]"]
    base = "base0"
    for index, clip in enumerate(clips):
        if clip["track"] != "video":
            continue
        visual = f"trim=start={float(clip['offset']):.3f}:duration={float(clip['duration']):.3f},setpts=PTS-STARTPTS,fps={fps},scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1"
        if clip.get("transition", "cut") == "fade":
            fade_duration = min(0.8, max(0.1, float(clip["duration"]) / 2))
            visual += f",format=rgba,fade=t=in:st=0:d={fade_duration:.3f}:alpha=1"
        visual += f",setpts=PTS-STARTPTS+{float(clip['start']):.3f}/TB"
        filters.append(f"[{index}:v]{visual}[v{index}]")
        next_base = f"base{index + 1}"
        filters.append(f"[{base}][v{index}]overlay=eof_action=pass:shortest=0[{next_base}]")
        base = next_base
    filters.append(f"[{base}]trim=duration={total:.3f},setpts=PTS-STARTPTS[vout]")
    base = "vout"
    if watermark_logo:
        logo_index = len(clips)
        filters.append(f"[{logo_index}:v]scale=120:-1[watermark]")
        filters.append("[vout][watermark]overlay=W-w-24:H-h-24:eof_action=repeat[vmarked]")
        base = "vmarked"

    audio_labels = []
    for index, clip in enumerate(clips):
        if clip["track"] == "video" or export_format == "gif":
            continue
        label = f"a{index}"
        delay = int(float(clip["start"]) * 1000)
        audio = f"atrim=start={float(clip['offset']):.3f}:duration={float(clip['duration']):.3f},asetpts=PTS-STARTPTS"
        if clip.get("transition", "cut") == "fade":
            fade_duration = min(0.8, max(0.1, float(clip["duration"]) / 2))
            audio += f",afade=t=in:st=0:d={fade_duration:.3f}"
        audio += f",volume={float(clip['volume']):.3f},adelay={delay}|{delay},aresample=44100"
        filters.append(f"[{index}:a]{audio}[{label}]")
        audio_labels.append(f"[{label}]")
    if audio_labels:
        filters.append(f"{''.join(audio_labels)}amix=inputs={len(audio_labels)}:duration=longest:normalize=0,atrim=duration={total:.3f}[aout]")
    command += ["-filter_complex", ";".join(filters), "-map", f"[{base}]"]
    if audio_labels and export_format != "gif":
        command += ["-map", "[aout]"]
    if export_format == "webm":
        command += ["-c:v", "libvpx-vp9", "-b:v", bitrate, "-c:a", "libopus"]
    elif export_format == "gif":
        command += ["-loop", "0"]
    else:
        command += ["-c:v", "libx264", "-b:v", bitrate, "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
        if audio_labels:
            command += ["-c:a", "aac"]
    command.append(str(output))
    process = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    _, stderr = await process.communicate()
    if process.returncode != 0:
        raise ProviderError("FFmpeg n’a pas pu assembler les clips et les pistes audio.", "failed")
    return output
