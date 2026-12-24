from __future__ import annotations

from ..config import settings
from .base import ProviderError, VideoProvider
from .kling import KlingProvider
from .luma import LumaProvider
from .runway import RunwayProvider
from .veo import VeoProvider

_PROVIDERS = {"kling": KlingProvider, "runway": RunwayProvider, "veo": VeoProvider, "luma": LumaProvider}


def capabilities() -> dict:
    media_ready = bool(settings.public_url and settings.media_signing_key)
    runway_key = bool(settings.runway_api_key)
    runway_modes = {}
    runway_quality_modes = {}
    for mode in RunwayProvider.capabilities["modes"]:
        requires_media = mode in {"image-to-video", "video-to-video", "video-edit", "keyframes", "references", "extend", "lipsync", "motion-control"}
        requires_key = runway_key and (media_ready or not requires_media)
        qualities = RunwayProvider.capabilities.get("mode_model_quality", {}).get(mode, RunwayProvider.capabilities["model_quality"])
        runway_quality_modes[mode] = {quality: bool(requires_key) for quality in qualities}
        runway_modes[mode] = any(runway_quality_modes[mode].values())

    def provider_entry(provider_class, configured: bool) -> dict:
        mode_configured = {
            mode: configured and (media_ready or mode not in {"image-to-video", "video-to-video", "video-edit", "keyframes", "references", "extend", "motion-control"})
            for mode in provider_class.capabilities["modes"]
        }
        return {"configured": any(mode_configured.values()), "mode_configured": mode_configured, **provider_class.capabilities}

    kling = provider_entry(KlingProvider, bool(settings.kling_api_key))
    kling["movement_mask"] = bool(settings.kling_api_key and media_ready and settings.kling_image_model == "kling-v1")
    kling["movement_mask_duration"] = 5
    if kling["movement_mask"]:
        kling.setdefault("mode_parameter_support", {})["image-to-video"] = {"seed": False}

    return {
        "kling": kling,
        "runway": {"configured": any(runway_modes.values()), "mode_configured": runway_modes, "mode_quality_configured": runway_quality_modes, **RunwayProvider.capabilities},
        "veo": provider_entry(VeoProvider, bool(settings.google_project_id and settings.google_output_uri)),
        "luma": provider_entry(LumaProvider, bool(settings.luma_api_key)),
    }


def get_provider(name: str) -> VideoProvider:
    provider_class = _PROVIDERS.get(name)
    if provider_class is None:
        raise ProviderError("Ce fournisseur n’est pas pris en charge.", "failed")
    return provider_class()
