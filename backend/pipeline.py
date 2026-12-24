from __future__ import annotations

import asyncio
import json
import mimetypes
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TypeVar

from . import credits
from .config import settings
from .editing import process_video
from .moderation import moderate_text
from .music import generate_music, generate_sfx
from .providers.base import ProviderError
from .providers.registry import get_provider
from .schemas import AudioRequest, MediaEditRequest, SubtitleRequest
from .storage import media_for_owner, media_token, read_media, store_job_output, store_working_segment
from .subtitles import transcribe_and_translate
from .tts import generate_voice

T = TypeVar("T")


async def _poll_with_retry(poll: Callable[[str], Awaitable[T]], remote_id: str, attempts: int = 3) -> T:
    """Retry read-only status checks without replaying provider submissions."""
    for attempt in range(attempts):
        try:
            return await poll(remote_id)
        except ProviderError as exc:
            if exc.outcome != "unknown" or attempt + 1 >= attempts:
                raise
            await asyncio.sleep(min(2**attempt, 4))
    raise RuntimeError("No provider poll attempt was made")


def _input_url(user_id: str, media_id: str | None) -> str | None:
    if not media_id:
        return None
    if not settings.public_url or not settings.media_signing_key:
        raise ProviderError("Configure UPAI_PUBLIC_URL et UPAI_MEDIA_SIGNING_KEY pour transmettre un média de référence.", "failed")
    item = media_for_owner(user_id, media_id)
    if not item:
        raise ProviderError("Le média de référence n’existe pas dans cet espace.", "failed")
    return f"{settings.public_url}/api/public/media/{media_id}?token={media_token(user_id, media_id)}"


def _commit(user_id: str, job_id: str, results: list[tuple[str, str, bytes]], *, lease_claimed: bool = False, duration_seconds: float | None = None) -> None:
    if not lease_claimed and not credits.claim_finalization(user_id, job_id):
        raise ProviderError("La finalisation est déjà prise en charge. Le résultat est gardé pour vérification.", "unknown")
    stored = []
    for name, mime, content in results:
        stored.append(store_job_output(user_id, job_id, name, mime, content, duration_seconds if mime.startswith("video/") else None))
        credits.record_finalization_artifacts(user_id, job_id, stored)
    try:
        result = credits.commit_media_and_completion(user_id, job_id, stored)
        if not result:
            raise RuntimeError("The finalization lease was lost")
    except Exception as exc:
        raise ProviderError("Le fournisseur a terminé, mais UPAI n’a pas pu enregistrer le média. Le crédit reste réservé pour rapprochement.", "unknown") from exc


async def _audio(job: dict, request: dict) -> None:
    credits.settle(job["user_id"], job["id"], "running", progress=5)
    audio_request = AudioRequest.model_validate(request)
    use_runway = bool(
        settings.runway_api_key
        and (
            (audio_request.kind == "voice" and (audio_request.voice_id or settings.runway_audio_config))
            or (audio_request.kind in {"music", "sfx"} and settings.runway_audio_config)
        )
    )
    if use_runway:
        from . import runway_audio

        remote_id = await runway_audio.submit_audio(request)
        credits.settle(job["user_id"], job["id"], "running", remote_id=remote_id, progress=10)
        result_url = None
        for iteration in range(360):
            await asyncio.sleep(5)
            status = await _poll_with_retry(runway_audio.poll_audio, remote_id)
            progress = max(10, min(94, status.progress if status.state == "completed" else 10 + iteration // 4))
            credits.settle(job["user_id"], job["id"], "running", remote_id=remote_id, progress=progress)
            if status.state == "failed":
                raise ProviderError(status.message or "Runway a échoué pendant la génération audio.", "failed")
            if status.state == "completed":
                result_url = status.result_url
                break
        if not result_url:
            raise ProviderError("Runway n’a pas terminé la tâche audio. Vérifie son statut avant toute nouvelle demande.", "unknown")
        if not credits.claim_finalization(job["user_id"], job["id"]):
            raise ProviderError("La finalisation audio est déjà prise en charge.", "unknown")
        content, mime = await runway_audio.download_audio(result_url)
    else:
        if not credits.claim_finalization(job["user_id"], job["id"]):
            raise ProviderError("La finalisation est déjà prise en charge.", "unknown")
        sample = None
        if audio_request.reference_media_id:
            media = media_for_owner(job["user_id"], audio_request.reference_media_id)
            if not media:
                raise ProviderError("L’échantillon audio n’existe pas dans cet espace.", "failed")
            sample = (read_media(media), media["mime_type"])
        if audio_request.kind in {"voice", "clone"}:
            content, mime = await generate_voice(audio_request, sample)
        elif audio_request.kind == "music":
            content, mime = await generate_music(audio_request)
        elif audio_request.kind == "sfx":
            content, mime = await generate_sfx(audio_request)
        else:
            raise ProviderError("Cette opération audio n’est pas prise en charge.", "failed")
    extension = mimetypes.guess_extension(mime) or ".wav"
    credits.settle(job["user_id"], job["id"], "finalizing", progress=95)
    _commit(job["user_id"], job["id"], [(f"upai-audio-{job['id']}{extension}", mime, content)], lease_claimed=True)


async def _voice_profile(job: dict, request: dict) -> None:
    from .schemas import VoiceProfileRequest

    voice_request = VoiceProfileRequest.model_validate(request)
    provider_name = "runway" if job["provider"] == "runway_voice" else "voicestudio" if job["provider"] == "voicestudio_voice" else None
    if not provider_name:
        raise ProviderError("Le fournisseur de profil vocal n’est pas reconnu.", "failed")
    credits.settle(job["user_id"], job["id"], "running", progress=5)

    sample = None
    audio_url = None
    if voice_request.source == "clone":
        sample = media_for_owner(job["user_id"], voice_request.reference_media_id or "")
        if not sample or not sample["mime_type"].startswith("audio/"):
            raise ProviderError("L’échantillon audio du profil vocal n’existe plus dans cet espace.", "failed")
        if provider_name == "runway":
            if not settings.public_url or not settings.media_signing_key:
                raise ProviderError("Configure UPAI_PUBLIC_URL et UPAI_MEDIA_SIGNING_KEY pour transmettre l’échantillon à Runway.", "failed")
            audio_url = f"{settings.public_url}/api/public/media/{sample['id']}?token={media_token(job['user_id'], sample['id'], ttl=3600)}"

    if provider_name == "voicestudio":
        from .voicestudio import create_profile

        sample_bytes = (read_media(sample), sample["mime_type"]) if sample else None
        provider_voice_id = await create_profile(voice_request.name.strip(), voice_request.source, prompt=voice_request.prompt, sample=sample_bytes, reference_text=voice_request.reference_text)
        state = "ready"
    else:
        from .runway_audio import create_voice

        provider_voice_id, state = await create_voice(voice_request.name.strip(), voice_request.source, prompt=voice_request.prompt, audio_url=audio_url)

    request["provider_voice_id"] = provider_voice_id
    credits.save_job_request(job["user_id"], job["id"], request, remote_id=provider_voice_id, progress=90)
    complete = credits.commit_voice_profile(
        job["user_id"], job["id"], job["worker_claim_token"], provider_name, provider_voice_id,
        voice_request.name.strip(), voice_request.source, state,
        "Votre voix UPAI est prête." if state.lower() == "ready" else "Votre voix UPAI est en préparation.",
    )
    if not complete:
        raise ProviderError("La voix distante existe peut-être. Son état doit être rapproché avant une nouvelle demande.", "unknown")


async def _avatar(job: dict, request: dict) -> None:
    from .schemas import AvatarVideoRequest

    avatar_request = AvatarVideoRequest.model_validate(request)
    provider = get_provider("runway")
    remote = await provider.submit_avatar_video({**avatar_request.model_dump(), "voice_id": request.get("voice_id")})
    credits.settle(job["user_id"], job["id"], "running", remote_id=remote.remote_id, progress=5)
    for iteration in range(360):
        await asyncio.sleep(5)
        status = await _poll_with_retry(provider.poll, remote.remote_id)
        credits.settle(job["user_id"], job["id"], "running", remote_id=remote.remote_id, progress=max(5, min(95, status.progress)))
        if status.state == "failed":
            raise ProviderError(status.message or "Runway a échoué pendant la vidéo avatar.", "failed")
        if status.state != "completed":
            continue
        result_urls = status.result_urls or ([status.result_url] if status.result_url else [])
        if not result_urls:
            raise ProviderError("Runway a terminé sans adresse de résultat exploitable.", "unknown")
        if not credits.claim_finalization(job["user_id"], job["id"]):
            raise ProviderError("La finalisation de la vidéo avatar est déjà prise en charge.", "unknown")
        content, mime = await provider.download(result_urls[0])
        if not mime.startswith("video/"):
            raise ProviderError("Runway n’a pas renvoyé une vidéo avatar.", "unknown")
        extension = mimetypes.guess_extension(mime) or ".mp4"
        duration = request.get("estimated_duration_seconds")
        try:
            from .ffmpeg_assembly import probe_video_duration

            duration = await probe_video_duration(content, f"upai-avatar-{job['id']}{extension}")
        except (FileNotFoundError, ProviderError):
            pass
        _commit(
            job["user_id"], job["id"],
            [(f"upai-avatar-{job['id']}{extension}", mime, content)],
            lease_claimed=True, duration_seconds=float(duration) if duration else None,
        )
        return
    raise ProviderError("Runway n’a pas terminé la vidéo avatar dans la fenêtre de suivi. Vérifie son statut avant toute nouvelle demande.", "unknown")


async def _subtitles(job: dict, request: dict) -> None:
    credits.settle(job["user_id"], job["id"], "running", progress=8)
    subtitle_request = SubtitleRequest.model_validate(request)
    media = media_for_owner(job["user_id"], subtitle_request.media_id)
    if not media:
        raise ProviderError("Le média sélectionné n’existe plus dans cet espace.", "failed")
    if not (media["mime_type"].startswith("video/") or media["mime_type"].startswith("audio/")):
        raise ProviderError("Les sous-titres automatiques exigent un fichier vidéo ou audio.", "failed")
    async def update_progress(value: int) -> None:
        credits.settle(job["user_id"], job["id"], "running", progress=value)

    with tempfile.TemporaryDirectory(prefix="upai-subtitle-") as directory:
        source = Path(directory) / (Path(media["file_name"]).name or "media")
        source.write_bytes(read_media(media))
        results = await transcribe_and_translate(
            str(source), media["file_name"], media["mime_type"],
            subtitle_request.source_language, subtitle_request.target_language, subtitle_request.style,
            progress=update_progress,
        )
    credits.settle(job["user_id"], job["id"], "running", progress=90)
    if not credits.claim_finalization(job["user_id"], job["id"]):
        raise ProviderError("La finalisation des sous-titres est déjà prise en charge.", "unknown")
    credits.settle(job["user_id"], job["id"], "finalizing", progress=95)
    _commit(job["user_id"], job["id"], results, lease_claimed=True)


async def _edit(job: dict, request: dict) -> None:
    edit_request = MediaEditRequest.model_validate(request)
    media = media_for_owner(job["user_id"], edit_request.media_id)
    if not media:
        raise ProviderError("La vidéo sélectionnée n’existe plus dans cet espace.", "failed")
    if not media["mime_type"].startswith("video/"):
        raise ProviderError("Cette opération demande un fichier vidéo.", "failed")
    credits.settle(job["user_id"], job["id"], "running", progress=12)
    with tempfile.TemporaryDirectory(prefix="upai-edit-") as directory:
        source = Path(directory) / (Path(media["file_name"]).name or "source.mp4")
        source.write_bytes(read_media(media))
        target = Path(directory) / "upai-edited.mp4"
        await process_video(
            source, target, edit_request.operation, edit_request.resolution, edit_request.fps
        )
        credits.settle(job["user_id"], job["id"], "running", progress=88)
        _commit(
            job["user_id"],
            job["id"],
            [(f"upai-{edit_request.operation}-{Path(media['file_name']).stem}.mp4", "video/mp4", target.read_bytes())],
            duration_seconds=media.get("duration_seconds"),
        )


def _segment_duration(total: int, supported: list[int]) -> int:
    choices = [value for value in supported if value <= 30 and total % value == 0]
    if not choices:
        raise ProviderError("Cette durée ne peut pas être répartie en clips compatibles avec le fournisseur.", "failed")
    return max(choices)


def _output_size(resolution: str, ratio: str) -> tuple[int, int]:
    base = {"720p": 720, "1080p": 1080, "4k": 2160}[resolution]
    widths = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5)}
    numerator, denominator = widths[ratio]
    if numerator >= denominator:
        height = base
        width = round(base * numerator / denominator / 2) * 2
    else:
        width = base
        height = round(base * denominator / numerator / 2) * 2
    return width, height


async def _video_segmented(job: dict, request: dict, provider, supported: dict) -> None:
    total = request["duration"]
    segment_duration = _segment_duration(total, supported["durations"])
    segments = total // segment_duration
    details = request.setdefault("_upai_segments", [])
    work_paths: list[str] = []
    clips: list[dict] = []
    cursor = 0

    for index in range(segments):
        segment = {"index": index, "duration": segment_duration, "state": "submitting"}
        if len(details) <= index:
            details.append(segment)
        else:
            details[index] = segment
        credits.save_job_request(job["user_id"], job["id"], request, progress=5 + round(index / segments * 75))

        segment_request = {**request, "duration": segment_duration, "variants": 1}
        for attempt in range(2):
            try:
                remote = await provider.submit(segment_request)
                break
            except ProviderError as exc:
                if attempt == 0 and exc.outcome == "failed" and "429" in str(exc):
                    await asyncio.sleep(2)
                    continue
                segment["state"] = "reconciliation" if exc.outcome == "unknown" else "failed"
                credits.save_job_request(job["user_id"], job["id"], request)
                raise
        else:
            raise ProviderError("Le fournisseur n’a pas confirmé la tâche de segment.", "unknown")

        segment["remote_id"] = remote.remote_id
        segment["state"] = "running"
        credits.save_job_request(job["user_id"], job["id"], request, remote_id=json.dumps([part.get("remote_id") for part in details], ensure_ascii=False), progress=5 + round(index / segments * 75))
        status = None
        for _ in range(360):
            await asyncio.sleep(5)
            status = await _poll_with_retry(provider.poll, remote.remote_id)
            progress = 5 + round((index + max(0, min(status.progress, 100)) / 100) / segments * 75)
            credits.settle(job["user_id"], job["id"], "running", remote_id=json.dumps([part.get("remote_id") for part in details], ensure_ascii=False), progress=progress)
            if status.state == "failed":
                segment["state"] = "failed"
                segment["error"] = status.message or "Le fournisseur a échoué sur un segment."
                credits.save_job_request(job["user_id"], job["id"], request)
                raise ProviderError(segment["error"], "failed")
            if status.state == "completed":
                break
        if not status or status.state != "completed":
            segment["state"] = "reconciliation"
            credits.save_job_request(job["user_id"], job["id"], request)
            raise ProviderError("Le fournisseur n’a pas confirmé la fin du segment. Vérifie son statut avant toute nouvelle demande.", "unknown")

        result_urls = status.result_urls or ([status.result_url] if status.result_url else [])
        if not result_urls:
            segment["state"] = "reconciliation"
            credits.save_job_request(job["user_id"], job["id"], request)
            raise ProviderError("Le fournisseur a terminé sans résultat de segment exploitable.", "unknown")
        segment["state"] = "completed"
        segment["result_url"] = result_urls[0]
        credits.save_job_request(job["user_id"], job["id"], request)

        if not credits.claim_finalization(job["user_id"], job["id"]):
            raise ProviderError("La finalisation du segment est déjà prise en charge.", "unknown")
        content, mime = await provider.download(result_urls[0])
        if request["provider"] == "veo":
            from .ffmpeg_assembly import trim_video

            content = await trim_video(content, segment_duration)
        if not mime.startswith("video/"):
            raise ProviderError("Le fournisseur n’a pas renvoyé une vidéo pour ce segment.", "unknown")
        path = store_working_segment(job["user_id"], job["id"], index, content)
        segment["state"] = "saved"
        segment["path"] = path
        credits.save_job_request(job["user_id"], job["id"], request)
        if not credits.release_finalization(job["user_id"], job["id"]):
            raise ProviderError("Le verrou du segment n’a pas pu être libéré. La réservation reste disponible pour rapprochement.", "unknown")

        work_paths.append(path)
        clips.append({"track": "video", "start": cursor, "duration": segment_duration, "offset": 0, "volume": 1, "path": path})
        cursor += segment_duration

    from .ffmpeg_assembly import assemble

    try:
        with tempfile.TemporaryDirectory(prefix="upai-long-") as directory:
            target = Path(directory) / "upai-assembled.mp4"
            width, height = _output_size(request["resolution"], request["aspect_ratio"])
            await assemble(clips, target, width=width, height=height, fps=request["fps"])
            content = target.read_bytes()
    except Exception as exc:
        raise ProviderError("Les clips ont été produits, mais FFmpeg n’a pas pu assembler le film. La réservation reste disponible pour rapprochement.", "unknown") from exc
    _commit(job["user_id"], job["id"], [(f"upai-video-{job['id']}.mp4", "video/mp4", content)], duration_seconds=total)
    for path in work_paths:
        Path(path).unlink(missing_ok=True)


def _apply_visual_direction(request: dict) -> dict:
    if request.get("mode") != "lipsync":
        style_hints = {
            "realistic": "Photorealistic live-action imagery.",
            "cinematic": "Cinematic film composition with controlled contrast and color grading.",
            "animation": "Animated visual style with coherent shapes and expressive motion.",
            "3d": "Three-dimensional rendered style with defined materials and lighting.",
            "drawing": "Illustrated drawing style with deliberate line work and color.",
        }
        style_hint = style_hints.get(request.get("visual_style", "realistic"), style_hints["realistic"])
        palette_hints = {
            "neutral": "Neutral color palette with restrained grading.",
            "warm": "Warm color palette with golden highlights and gentle grading.",
            "cool": "Cool color palette with blue-grey tones and restrained grading.",
            "monochrome": "Monochrome palette with clear tonal separation.",
            "high-contrast": "High-contrast palette with deep shadows and controlled highlights.",
        }
        palette_hint = palette_hints.get(request.get("color_palette", "neutral"), palette_hints["neutral"])
        request["prompt"] = f"{request.get('prompt', '').strip()}\n{style_hint}\n{palette_hint}".strip()
    return request


async def _video(job: dict, request: dict) -> None:
    provider = get_provider(request["provider"])
    supported = provider.capabilities
    _apply_visual_direction(request)
    if request["mode"] not in supported["modes"]:
        raise ProviderError("Ce mode est grisé car le fournisseur choisi ne le prend pas en charge.", "failed")
    segmented = request["duration"] in supported.get("assembled_durations", [])
    duration_follows_input = request["mode"] in supported.get("mode_duration_follows_input", [])
    if request["duration"] not in supported["durations"] and not segmented and not duration_follows_input:
        raise ProviderError("Cette durée est indisponible pour le fournisseur choisi.", "failed")
    mode_resolutions = supported.get("mode_resolutions", {}).get(request["mode"])
    if request["mode"] in supported.get("mode_resolution_follows_input", []):
        pass
    elif mode_resolutions is not None:
        mode_quality = request.get("model_quality", "high")
        if request["resolution"] not in mode_resolutions.get(mode_quality, []):
            raise ProviderError("Cette résolution est indisponible pour le fournisseur choisi.", "failed")
    elif request["resolution"] not in supported["resolutions"]:
        raise ProviderError("Cette résolution est indisponible pour le fournisseur choisi.", "failed")
    mode_ratios = supported.get("mode_ratios", {}).get(request["mode"])
    if request["mode"] not in supported.get("mode_ratio_follows_input", []) and request["aspect_ratio"] not in (mode_ratios if mode_ratios is not None else supported["ratios"]):
        if request["mode"] not in {"extend", "video-edit"}:
            raise ProviderError("Ce format est indisponible pour le fournisseur choisi.", "failed")
    mode_qualities = supported.get("mode_model_quality", {}).get(request["mode"], supported.get("model_quality", []))
    if request["model_quality"] not in mode_qualities:
        raise ProviderError("Ce modèle n’est pas disponible pour le fournisseur choisi.", "failed")
    mode_variants = supported.get("mode_variants", {}).get(request["mode"], supported.get("variants", []))
    if request["variants"] not in mode_variants:
        raise ProviderError("Ce nombre de variantes n’est pas pris en charge par le fournisseur choisi.", "failed")
    mode_fps = supported.get("mode_fps", {}).get(request["mode"], supported.get("fps", []))
    if mode_fps and request["fps"] not in mode_fps:
        raise ProviderError("Cette fréquence d’images est indisponible pour le mode choisi.", "failed")
    if not mode_fps and request["fps"] != 24:
        raise ProviderError("Ce mode ne permet pas de choisir la fréquence d’images.", "failed")
    mode_parameters = supported.get("mode_parameter_support", {}).get(request["mode"], {})
    for key, default in (("seed", None), ("camera", "static"), ("framing", "wide"), ("depth_of_field", 0.5), ("focal_length", 50), ("motion_strength", 50), ("prompt_adherence", 70)):
        if not mode_parameters.get(key, supported.get(key, False)) and request.get(key) != default:
            raise ProviderError(f"Le réglage {key} n’est pas pris en charge par le fournisseur choisi.", "failed")
    if segmented:
        if request["mode"] != "text-to-video" or request["variants"] != 1:
            raise ProviderError("Les séquences longues sont disponibles en texte vers vidéo, une variante à la fois.", "failed")
        if any(request.get(key) for key in ("start_media_id", "end_media_id", "source_media_id", "character_media_id", "reference_media_ids")):
            raise ProviderError("Les séquences longues en plusieurs clips n’acceptent pas encore de médias de référence.", "failed")
        await moderate_text(request["prompt"] + "\n" + request.get("negative_prompt", ""))
        await _video_segmented(job, request, provider, supported)
        return
    request["start_image_url"] = _input_url(job["user_id"], request.get("start_media_id"))
    request["end_image_url"] = _input_url(job["user_id"], request.get("end_media_id"))
    request["source_video_url"] = _input_url(job["user_id"], request.get("source_media_id"))
    request["mask_url"] = _input_url(job["user_id"], request.get("mask_media_id"))
    request["dynamic_mask_url"] = _input_url(job["user_id"], request.get("dynamic_mask_media_id"))
    request["static_mask_url"] = _input_url(job["user_id"], request.get("static_mask_media_id"))
    request["character_media_url"] = _input_url(job["user_id"], request.get("character_media_id"))
    request["character_media_type"] = None
    source_duration_seconds = None
    if request.get("source_media_id"):
        source_item = media_for_owner(job["user_id"], request["source_media_id"])
        if not source_item or not source_item["mime_type"].startswith("video/"):
            raise ProviderError("Le média source doit être une vidéo de cet espace.", "failed")
        source_duration_seconds = source_item.get("duration_seconds")
        request["source_duration_seconds"] = source_duration_seconds
        request["source_video_mime_type"] = source_item["mime_type"]
        max_source_duration = supported.get("mode_max_source_duration_seconds", {}).get(request["mode"])
        if max_source_duration is not None and (source_duration_seconds is None or float(source_duration_seconds) > max_source_duration):
            raise ProviderError(f"La vidéo source doit durer au plus {max_source_duration} secondes pour ce mode.", "failed")
    allowed_durations = supported.get("mode_durations", {}).get(request["mode"], supported["durations"])
    if not duration_follows_input and request["duration"] not in allowed_durations and not segmented:
        raise ProviderError("Cette durée est indisponible pour le mode choisi.", "failed")
    if request["mode"] == "lipsync":
        if not request.get("source_video_url") or not request.get("character_media_url"):
            raise ProviderError("Une vidéo de performance et un média de personnage sont requis.", "failed")
        if source_duration_seconds is None or not 3 <= float(source_duration_seconds) <= 30:
            raise ProviderError("La vidéo de performance Runway doit durer entre 3 et 30 secondes.", "failed")
        character_item = media_for_owner(job["user_id"], request["character_media_id"])
        if not character_item or not (character_item["mime_type"].startswith("image/") or character_item["mime_type"].startswith("video/")):
            raise ProviderError("Le média du personnage doit être une image ou une vidéo de cet espace.", "failed")
        if request["character_media_id"] == request["source_media_id"]:
            raise ProviderError("Choisissez deux médias distincts pour le personnage et la performance.", "failed")
        request["character_media_type"] = "image" if character_item["mime_type"].startswith("image/") else "video"
    if request.get("reference_media_ids"):
        request["reference_urls"] = [_input_url(job["user_id"], media_id) for media_id in request["reference_media_ids"]]
        mode_limits = supported.get("mode_max_references", {}).get(request["mode"], {})
        max_references = mode_limits.get(request.get("model_quality", "high"), supported.get("max_references", 0))
        if len(request["reference_urls"]) > max_references:
            raise ProviderError("Le fournisseur choisi n’accepte pas autant d’images de référence.", "failed")
    if request.get("mode") in {"video-to-video", "video-edit", "extend", "lipsync", "motion-control"} and not request.get("source_video_url"):
        raise ProviderError("Ajoute la vidéo source dans le projet avant de lancer ce mode.", "failed")
    if request.get("mode") in {"image-to-video", "motion-control"}:
        character = media_for_owner(job["user_id"], request.get("start_media_id") or "")
        if not character or not character["mime_type"].startswith("image/"):
            raise ProviderError("Ce mode demande une image de personnage appartenant à cet espace.", "failed")
    if request.get("mode") == "motion-control":
        maximum = 10 if request.get("character_orientation", "video") == "image" else 30
        if source_duration_seconds is None or not 3 <= float(source_duration_seconds) <= maximum:
            raise ProviderError(f"La vidéo de mouvement doit durer entre 3 et {maximum} secondes pour cette orientation.", "failed")
    if request.get("prompt", "").strip():
        await moderate_text(request["prompt"] + "\n" + request.get("negative_prompt", ""))
    image_ids = [request.get("start_media_id"), request.get("end_media_id"), request.get("mask_media_id"), request.get("dynamic_mask_media_id"), request.get("static_mask_media_id"), request.get("character_media_id"), *request.get("reference_media_ids", [])]
    from pathlib import Path
    from .moderation import moderate_image

    for media_id in {value for value in image_ids if value}:
        item = media_for_owner(job["user_id"], media_id)
        if not item:
            raise ProviderError("Un média de référence n’existe pas dans cet espace.", "failed")
        if item["mime_type"].startswith("image/"):
            await moderate_image(read_media(item), item["mime_type"])
    for mask_id in (request.get("mask_media_id"), request.get("dynamic_mask_media_id"), request.get("static_mask_media_id")):
        if mask_id:
            mask_item = media_for_owner(job["user_id"], mask_id)
            if not mask_item or not mask_item["mime_type"].startswith("image/"):
                raise ProviderError("Chaque masque doit être une image importée dans cet espace.", "failed")

    # One safe retry is allowed only for an explicit HTTP 429 rejection. A timeout,
    # server error or accepted remote task is never replayed automatically.
    remote = None
    for attempt in range(2):
        try:
            remote = await provider.submit(request)
            break
        except ProviderError as exc:
            if attempt == 0 and exc.outcome == "failed" and "429" in str(exc):
                await asyncio.sleep(2)
                continue
            raise
    if remote is None:
        raise ProviderError("Le fournisseur n’a pas confirmé la tâche.", "unknown")
    credits.settle(job["user_id"], job["id"], "running", remote_id=remote.remote_id, progress=5)
    for iteration in range(360):
        await asyncio.sleep(5)
        status = await _poll_with_retry(provider.poll, remote.remote_id)
        credits.settle(job["user_id"], job["id"], "running", progress=max(5, min(95, status.progress)), remote_id=remote.remote_id)
        if status.state == "failed":
            raise ProviderError(status.message or "Le fournisseur a échoué avant de produire un résultat.", "failed")
        if status.state == "completed":
            result_urls = status.result_urls or ([status.result_url] if status.result_url else [])
            if not result_urls:
                raise ProviderError("Le fournisseur a terminé sans adresse de résultat exploitable.", "unknown")
            if len(result_urls) < request["variants"]:
                raise ProviderError("Le fournisseur a terminé sans fournir toutes les variantes demandées. La réservation reste disponible pour rapprochement.", "unknown")
            if not credits.claim_finalization(job["user_id"], job["id"]):
                raise ProviderError("La finalisation est déjà prise en charge. Le résultat est gardé pour vérification.", "unknown")
            from .ffmpeg_assembly import trim_video

            results = []
            for index, result_url in enumerate(result_urls[:request["variants"]], start=1):
                content, mime = await provider.download(result_url)
                if request["provider"] == "veo" and request["mode"] != "video-edit":
                    content = await trim_video(content, request["duration"])
                    mime = "video/mp4"
                extension = ".mp4" if mime.startswith("video/") else mimetypes.guess_extension(mime) or ".bin"
                suffix = f"-variante-{index}" if request["variants"] > 1 else ""
                results.append((f"upai-video-{job['id']}{suffix}{extension}", mime, content))
            output_duration = source_duration_seconds if request["mode"] in {"video-edit", "lipsync", "motion-control"} else request["duration"]
            if request["mode"] == "extend" and source_duration_seconds:
                output_duration += source_duration_seconds
            _commit(job["user_id"], job["id"], results, lease_claimed=True, duration_seconds=output_duration)
            return
    raise ProviderError("Le fournisseur n’a pas fini dans la fenêtre de suivi. Vérifie le statut avant de relancer.", "unknown")


async def process_job(job: dict) -> None:
    job_id = job["id"]
    try:
        import json

        request = json.loads(job["request_json"])
        if request.get("modality") == "audio":
            await _audio(job, request)
        elif request.get("modality") == "voice_profile":
            await _voice_profile(job, request)
        elif request.get("modality") == "avatar":
            await _avatar(job, request)
        elif request.get("modality") == "subtitle":
            await _subtitles(job, request)
        elif request.get("modality") == "edit":
            await _edit(job, request)
        else:
            await _video(job, request)
    except ProviderError as exc:
        credits.settle(job["user_id"], job_id, "failed" if exc.outcome == "failed" else "reconciliation", error=str(exc))
    except Exception as exc:
        from .moderation import ModerationError

        if isinstance(exc, ModerationError):
            credits.settle(job["user_id"], job_id, "failed", error=str(exc))
            return
        credits.settle(job["user_id"], job_id, "reconciliation", error="Résultat à vérifier avec le fournisseur.")
