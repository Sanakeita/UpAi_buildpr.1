from __future__ import annotations

import httpx

from .config import settings


class ModerationError(ValueError):
    pass


async def moderate_text(text: str) -> None:
    if not text or len(text) > settings.max_prompt_chars:
        raise ModerationError("Le texte est vide ou dépasse la limite autorisée.")
    if not settings.moderation_url:
        raise ModerationError("Configure MODERATION_URL avant d’envoyer une demande à un fournisseur.")
    headers = {"Authorization": f"Bearer {settings.moderation_api_key}"} if settings.moderation_api_key else {}
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            response = await client.post(settings.moderation_url + "/text", headers=headers, json={"input": text})
        response.raise_for_status()
        result = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ModerationError("La vérification de modération est indisponible.") from exc
    if result.get("flagged") is True or result.get("allowed") is False:
        raise ModerationError("Cette demande ne peut pas être transmise au fournisseur.")


def validate_upload(name: str, content_type: str, content: bytes) -> None:
    if not content or len(content) > settings.max_upload_bytes:
        raise ModerationError("Fichier vide ou supérieur à la limite de taille.")
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    allowed = {
        "image/png": {"png"}, "image/jpeg": {"jpg", "jpeg"}, "image/webp": {"webp"},
        "video/mp4": {"mp4"}, "video/webm": {"webm"},
        "audio/wav": {"wav"}, "audio/x-wav": {"wav"}, "audio/mpeg": {"mp3"}, "audio/ogg": {"ogg"},
    }
    if ext not in allowed.get(content_type.lower(), set()):
        raise ModerationError("Type de fichier non accepté.")


async def moderate_image(content: bytes, content_type: str) -> None:
    if not content_type.startswith("image/"):
        return
    if not settings.moderation_url:
        raise ModerationError("Configure MODERATION_URL avant d’envoyer une image à un fournisseur.")
    headers = {"Authorization": f"Bearer {settings.moderation_api_key}"} if settings.moderation_api_key else {}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(settings.moderation_url + "/image", headers=headers, files={"file": ("reference", content, content_type)})
        response.raise_for_status()
        result = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ModerationError("La vérification de l’image est indisponible.") from exc
    if result.get("flagged") is True or result.get("allowed") is False:
        raise ModerationError("Cette image ne peut pas être transmise au fournisseur.")
