from __future__ import annotations

import asyncio
from pathlib import Path

from .config import settings
from .providers.base import ProviderError


def video_filter(operation: str, resolution: str, fps: int) -> str:
    if operation == "stabilize":
        return "deshake"
    if operation == "upscale":
        edge = 2160 if resolution == "4k" else 1080
        return (
            f"scale='if(gte(iw,ih),-2,{edge})':"
            f"'if(gte(iw,ih),{edge},-2)':flags=lanczos"
        )
    if operation == "interpolate":
        return f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
    raise ProviderError("Cette opération vidéo n’est pas prise en charge.", "failed")


async def process_video(source: str, destination: Path, operation: str, resolution: str, fps: int) -> Path:
    source_path = Path(source)
    if not source_path.is_file():
        raise ProviderError("La vidéo sélectionnée n’est plus disponible.", "failed")
    video = video_filter(operation, resolution, fps)
    command = [
        settings.ffmpeg_path,
        "-hide_banner",
        "-y",
        "-i",
        str(source_path),
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        "-vf",
        video,
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        str(destination),
    ]
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await process.communicate()
    except FileNotFoundError as exc:
        raise ProviderError("FFmpeg n’est pas installé ou FFMPEG_PATH est invalide.", "failed") from exc
    if process.returncode != 0 or not destination.is_file() or destination.stat().st_size == 0:
        detail = stderr.decode("utf-8", "replace")[-900:].strip()
        if "No such filter" in detail or "not found" in detail:
            raise ProviderError("La version de FFmpeg installée ne contient pas le filtre demandé.", "failed")
        raise ProviderError("FFmpeg n’a pas pu traiter cette vidéo.", "failed")
    return destination
