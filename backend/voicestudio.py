from __future__ import annotations

import re

import httpx

from .config import settings
from .providers.base import ProviderError


async def create_profile(
    name: str,
    source: str,
    *,
    prompt: str = "",
    sample: tuple[bytes, str] | None = None,
    reference_text: str = "",
) -> str:
    """Create a saved VoiceStudio profile and return its stable profile ID."""
    if not settings.voicestudio_url or not settings.omnivoice_api_key:
        raise ProviderError("Configure VOICESTUDIO_URL et OMNIVOICE_API_KEY pour les profils vocaux.", "failed")
    if source not in {"design", "clone"}:
        raise ProviderError("Type de profil vocal non pris en charge.", "failed")
    if source == "clone" and not sample:
        raise ProviderError("Un échantillon audio est requis pour cloner une voix.", "failed")

    data = {"name": name, "kind": source, "language": "Auto"}
    files = None
    if source == "design":
        data.update({"instruct": prompt, "vd_states": "{}"})
    else:
        data["ref_text"] = reference_text.strip()
        mime = sample[1].split(";", 1)[0].strip() or "audio/wav"
        suffix = {"audio/mpeg": ".mp3", "audio/ogg": ".ogg", "audio/webm": ".webm"}.get(mime, ".wav")
        files = {"ref_audio": (f"voice-reference{suffix}", sample[0], mime)}

    headers = {"Authorization": f"Bearer {settings.omnivoice_api_key}"}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=10)) as client:
            response = await client.post(
                f"{settings.voicestudio_url}/profiles",
                headers=headers,
                data=data,
                files=files,
            )
        if response.status_code >= 400:
            outcome = "failed" if response.status_code < 500 else "unknown"
            raise ProviderError(f"VoiceStudio a refusé le profil vocal ({response.status_code}).", outcome)
        body = response.json()
    except ProviderError:
        raise
    except httpx.HTTPError as exc:
        raise ProviderError("VoiceStudio n’a pas confirmé l’enregistrement du profil. Son état doit être vérifié.", "unknown") from exc
    except ValueError as exc:
        raise ProviderError("VoiceStudio a renvoyé une réponse illisible pour le profil vocal.", "unknown") from exc

    profile_id = body.get("id") if isinstance(body, dict) else None
    if not isinstance(profile_id, str) or not re.fullmatch(r"[0-9a-f]{8}", profile_id):
        raise ProviderError("VoiceStudio n’a pas renvoyé d’identifiant de profil reconnu.", "unknown")
    return profile_id
