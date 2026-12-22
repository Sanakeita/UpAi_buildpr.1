from __future__ import annotations

from .providers.base import ProviderError


_RATIOS = {"16:9": "1280:720", "9:16": "720:1280", "1:1": "960:960"}


def runway_act_two_payload(request: dict) -> dict:
    """Build Runway Act Two input from owner-checked UPAI media URLs."""
    character_url = request.get("character_media_url")
    performance_url = request.get("source_video_url")
    character_type = request.get("character_media_type")
    if not character_url or not performance_url or character_type not in {"image", "video"}:
        raise ProviderError("Choisissez une image ou une vidéo de personnage et une vidéo de performance.", "failed")
    duration = request.get("source_duration_seconds")
    if duration is None or not 3 <= float(duration) <= 30:
        raise ProviderError("La vidéo de performance Runway doit durer entre 3 et 30 secondes.", "failed")
    ratio = _RATIOS.get(request.get("aspect_ratio", "16:9"))
    if not ratio:
        raise ProviderError("Ce format n’est pas pris en charge pour la synchronisation labiale Runway.", "failed")
    intensity = min(5, max(1, round(float(request.get("motion_strength", 50)) / 25) + 1))
    payload = {
        "model": "act_two",
        "character": {"type": character_type, "uri": character_url},
        "reference": {"type": "video", "uri": performance_url},
        "bodyControl": bool(request.get("body_control", False)),
        "expressionIntensity": intensity,
        "ratio": ratio,
    }
    if request.get("seed") is not None:
        payload["seed"] = request["seed"]
    return payload
