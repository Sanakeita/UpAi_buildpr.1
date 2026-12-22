from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from .config import settings
from .providers.base import ProviderError, require_http_url


@dataclass(frozen=True)
class AudioTaskStatus:
    state: str
    progress: int
    result_url: str | None = None
    message: str | None = None


def configured() -> bool:
    return bool(settings.runway_api_key and settings.runway_audio_config)


def _headers() -> dict[str, str]:
    if not settings.runway_api_key:
        raise ProviderError("RUNWAY_API_KEY n’est pas configurée.", "failed")
    return {
        "Authorization": f"Bearer {settings.runway_api_key}",
        "X-Runway-Version": settings.runway_version,
        "Content-Type": "application/json",
    }


def _response_error(response: httpx.Response, provider: str) -> ProviderError:
    outcome = "failed" if 400 <= response.status_code < 500 else "unknown"
    detail = ""
    try:
        body = response.json()
        detail = str(body.get("error") or body.get("message") or "")[:240]
    except ValueError:
        pass
    suffix = f" {detail}" if detail else ""
    return ProviderError(f"{provider} a refusé la demande ({response.status_code}).{suffix}", outcome)


async def submit_audio(request: dict) -> str:
    headers = _headers()
    kind = request["kind"]
    if kind == "voice":
        if request.get("voice_id"):
            body: dict[str, Any] = {
                "model": "eleven_multilingual_v2",
                "promptText": request["text"],
                "voice": {"type": "custom", "id": request["voice_id"]},
            }
        else:
            body = {
                "configId": settings.runway_audio_config,
                "input": {"type": "speech", "promptText": request["text"]},
            }
        endpoint = "/text_to_speech" if request.get("voice_id") else "/generate/audio"
    elif kind == "music":
        if not settings.runway_audio_config:
            raise ProviderError("Configure RUNWAY_AUDIO_CONFIG pour la génération audio UPAI.", "failed")
        if len(request["text"]) > 5000 or request["duration"] < 3:
            raise ProviderError("Runway exige un prompt de 5 000 caractères maximum et une musique d’au moins 3 secondes.", "failed")
        body = {"configId": settings.runway_audio_config, "input": {"type": "music", "promptText": request["text"], "duration": request["duration"]}}
        endpoint = "/generate/audio"
    elif kind == "sfx":
        if not settings.runway_audio_config:
            raise ProviderError("Configure RUNWAY_AUDIO_CONFIG pour la génération audio UPAI.", "failed")
        if len(request["text"]) > 5000 or request["duration"] > 30:
            raise ProviderError("Runway limite la description à 5 000 caractères et la durée d’un bruitage à 30 secondes.", "failed")
        body = {"configId": settings.runway_audio_config, "input": {"type": "audio", "promptText": request["text"], "duration": request["duration"]}}
        endpoint = "/generate/audio"
    else:
        raise ProviderError("Cette opération audio n’est pas prise en charge par Runway.", "failed")

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(f"{settings.runway_base_url}{endpoint}", headers=headers, json=body)
    except httpx.HTTPError as exc:
        raise ProviderError("Runway n’a pas confirmé la création de la tâche audio.", "unknown") from exc
    if response.status_code >= 400:
        raise _response_error(response, "Runway")
    task_id = response.json().get("id") or response.json().get("task_id")
    if not isinstance(task_id, str) or not task_id:
        raise ProviderError("Runway n’a pas renvoyé d’identifiant de tâche audio.", "unknown")
    return task_id


def _output_url(value: Any) -> str | None:
    if isinstance(value, str) and value.startswith("https://"):
        return value
    if isinstance(value, list):
        for item in value:
            found = _output_url(item)
            if found:
                return found
    if isinstance(value, dict):
        for key in ("audio", "audioUrl", "url", "output", "asset", "uri"):
            found = _output_url(value.get(key))
            if found:
                return found
        for item in value.values():
            found = _output_url(item)
            if found:
                return found
    return None


async def poll_audio(task_id: str) -> AudioTaskStatus:
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(f"{settings.runway_base_url}/tasks/{task_id}", headers=_headers())
    except httpx.HTTPError as exc:
        raise ProviderError("L’état de la tâche audio Runway n’a pas pu être vérifié.", "unknown") from exc
    if response.status_code >= 400:
        raise ProviderError("Runway n’a pas renvoyé l’état de la tâche audio.", "unknown")
    payload = response.json()
    state = str(payload.get("status", "PENDING")).upper()
    if state == "SUCCEEDED":
        url = _output_url(payload.get("output"))
        if not url:
            raise ProviderError("Runway a terminé sans URL audio exploitable.", "unknown")
        require_http_url(url)
        return AudioTaskStatus("completed", 100, url)
    if state in {"FAILED", "CANCELLED", "CANCELED"}:
        return AudioTaskStatus("failed", 100, message=str(payload.get("failure") or payload.get("error") or "Runway a échoué pendant la génération audio."))
    return AudioTaskStatus("running", 50)


async def download_audio(url: str) -> tuple[bytes, str]:
    require_http_url(url)
    try:
        async with httpx.AsyncClient(timeout=240, follow_redirects=True) as client:
            response = await client.get(url)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ProviderError("Le résultat audio Runway n’a pas pu être téléchargé.", "unknown") from exc
    mime = response.headers.get("content-type", "").split(";")[0].lower()
    if mime not in {"audio/wav", "audio/x-wav", "audio/mpeg", "audio/ogg", "audio/flac"}:
        raise ProviderError("Runway n’a pas renvoyé un fichier audio reconnu.", "unknown")
    return response.content, mime


async def create_voice(name: str, source: str, *, prompt: str = "", audio_url: str | None = None) -> tuple[str, str]:
    if source == "design":
        if len(prompt.strip()) < 20:
            raise ProviderError("La description de la voix doit contenir au moins 20 caractères.", "failed")
        origin = {"type": "text", "prompt": prompt.strip(), "model": "eleven_ttv_v3"}
    elif source == "clone" and audio_url:
        require_http_url(audio_url)
        origin = {"type": "audio", "audio": audio_url}
    else:
        raise ProviderError("Les informations de création ou de clonage de voix sont incomplètes.", "failed")
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(f"{settings.runway_base_url}/voices", headers=_headers(), json={"name": name, "from": origin})
    except httpx.HTTPError as exc:
        raise ProviderError("Runway n’a pas confirmé la création de la voix.", "unknown") from exc
    if response.status_code >= 400:
        raise _response_error(response, "Runway")
    payload = response.json()
    voice_id = payload.get("id")
    state = str(payload.get("status") or "PROCESSING").lower()
    if not isinstance(voice_id, str) or not voice_id:
        raise ProviderError("Runway n’a pas renvoyé l’identifiant de la voix.", "unknown")
    return voice_id, state


async def get_voice(voice_id: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(f"{settings.runway_base_url}/voices/{voice_id}", headers=_headers())
    except httpx.HTTPError as exc:
        raise ProviderError("L’état de la voix Runway n’a pas pu être vérifié.", "unknown") from exc
    if response.status_code >= 400:
        raise ProviderError("Runway n’a pas renvoyé l’état de la voix.", "unknown")
    return response.json()
