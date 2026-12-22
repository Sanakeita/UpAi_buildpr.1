from __future__ import annotations

import httpx

from .config import settings
from .providers.base import ProviderError
from .schemas import AudioRequest


async def generate_voice(request: AudioRequest, sample: tuple[bytes, str] | None = None) -> tuple[bytes, str]:
    if not settings.voicestudio_url or not settings.omnivoice_api_key:
        raise ProviderError("Configure VOICESTUDIO_URL et OMNIVOICE_API_KEY pour la voix.", "failed")
    language = {"fr": "French", "en": "English", "ar": "Arabic"}[request.language]
    form = {"text": request.text, "language": language, "duration": str(request.duration), "instruct": request.tone, "speed": str(request.speed)}
    if request.voice_provider == "voicestudio" and request.voice_id:
        form["profile_id"] = request.voice_id
    files = {"ref_audio": ("voice-reference.wav", sample[0], sample[1])} if sample else None
    if sample:
        if not request.reference_text.strip():
            raise ProviderError("Ajoute le texte prononcé dans l’échantillon de référence.", "failed")
        form["ref_text"] = request.reference_text.strip()
    try:
        async with httpx.AsyncClient(timeout=240) as client:
            response = await client.post(f"{settings.voicestudio_url}/generate", headers={"Authorization": f"Bearer {settings.omnivoice_api_key}"}, data=form, files=files)
    except httpx.HTTPError as exc:
        raise ProviderError("La connexion VoiceStudio est interrompue. Le statut doit être vérifié avant une nouvelle tentative.", "unknown") from exc
    if response.status_code >= 400:
        outcome = "failed" if 400 <= response.status_code < 500 else "unknown"
        raise ProviderError(f"VoiceStudio a refusé la génération ({response.status_code}).", outcome)
    mime = response.headers.get("content-type", "").split(";")[0].lower()
    if mime not in {"audio/wav", "audio/x-wav", "audio/mpeg", "audio/ogg"}:
        raise ProviderError("VoiceStudio n’a pas renvoyé un fichier audio reconnu.", "unknown")
    return response.content, mime
