from __future__ import annotations

import httpx

from .config import settings
from .providers.base import ProviderError
from .schemas import AudioRequest


async def generate_music(request: AudioRequest) -> tuple[bytes, str]:
    return await _generate(
        "/api/music/generate",
        {"prompt": request.text, "lyrics": "", "duration": request.duration, "direction": {"mood": request.tone}},
    )


async def generate_sfx(request: AudioRequest) -> tuple[bytes, str]:
    return await _generate("/api/sfx/generate", {"prompt": request.text, "duration": request.duration})


async def _generate(path: str, payload: dict) -> tuple[bytes, str]:
    if not settings.voicestudio_url or not settings.omnivoice_api_key:
        raise ProviderError("Configure VoiceStudio pour générer la musique et les bruitages.", "failed")
    headers = {"Authorization": f"Bearer {settings.omnivoice_api_key}"}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=10)) as client:
            response = await client.post(settings.voicestudio_url + path, headers=headers, json=payload)
            if response.status_code >= 400:
                outcome = "failed" if response.status_code < 500 else "unknown"
                raise ProviderError(f"VoiceStudio a refusé la génération ({response.status_code}).", outcome)
            body = response.json()
            audio_url = body.get("audio_url")
            if not isinstance(audio_url, str) or not audio_url.startswith("/audio/"):
                raise ProviderError("VoiceStudio n’a pas renvoyé de chemin audio reconnu.", "unknown")
            result = await client.get(settings.voicestudio_url + audio_url, headers=headers)
            result.raise_for_status()
    except ProviderError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise ProviderError("La connexion VoiceStudio est interrompue. Le statut doit être vérifié.", "unknown") from exc
    mime = result.headers.get("content-type", "").split(";")[0].lower()
    if mime not in {"audio/wav", "audio/x-wav", "audio/mpeg", "audio/ogg"}:
        raise ProviderError("VoiceStudio n’a pas renvoyé un fichier audio reconnu.", "unknown")
    return result.content, mime
