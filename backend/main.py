from __future__ import annotations

import asyncio
import json
import math
import mimetypes
import re
import shutil
import tempfile
import zipfile
import httpx
from contextlib import closing
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qs, urlparse
from uuid import UUID
from uuid import UUID

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from . import credits
from .auth import current_user
from .memory import AssetIndexRequest, AssetSearchRequest, ReuseEvaluateRequest, evaluate_reuse, get_asset, index_asset, revoke_asset, search_assets
from .config import ROOT, settings
from .ffmpeg_assembly import assemble, probe_video_duration
from .moderation import ModerationError, moderate_image, moderate_text, validate_upload
from .providers.base import ProviderError
from .providers.registry import capabilities
from .queue import jobs
from .schemas import AdminCreditAdjustment, AdminRoleUpdate, AssemblyRequest, AudioRequest, AvatarVideoRequest, GenerationRequest, MediaEditRequest, ProjectInput, StoryboardRequest, SubtitleRequest, UserSettings, VoiceProfileRequest
from .storage import connect, create_signed_url, decode_stable_cursor, download_object, encode_stable_cursor, initialize, media_for_job_owner, media_for_owner, media_list, new_id, pending_artifacts_for_job_owner, read_media, row_dict, save_upload, update_media_duration, validate_media_token
from .storyboard import StoryboardBlocked, StoryboardProviderError, StoryboardUnavailable, generate_storyboard


@asynccontextmanager
async def lifespan(_app: FastAPI):
    cloud_ready = all((settings.supabase_url, settings.supabase_anon_key, settings.supabase_service_role_key, settings.database_url))
    _app.state.cloud_configured = cloud_ready
    if cloud_ready:
        initialize()
        await jobs.start()
    try:
        yield
    finally:
        if cloud_ready:
            await jobs.stop()


app = FastAPI(title="UPAI Studio API", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_credentials=True, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"], allow_headers=["Authorization", "Content-Type", "Idempotency-Key"])

User = Annotated[str, Depends(current_user)]


def _owner_job(user_id: str, job_id: str) -> dict:
    with closing(connect()) as db:
        item = row_dict(db.execute("SELECT * FROM jobs WHERE id=? AND user_id=?", (job_id, user_id)).fetchone())
    if not item:
        raise HTTPException(404, "Tâche introuvable.")
    item["request_json"] = None
    item["results"] = [
        {"id": media["id"], "file_name": media["file_name"], "mime_type": media["mime_type"], "download_url": create_signed_url(media["path"])}
        for media in media_for_job_owner(user_id, job_id)
    ]
    if not item["results"] and item["state"] == "reconciliation":
        item["results"] = [
            {"id": media["id"], "file_name": media["file_name"], "mime_type": media["mime_type"], "download_url": create_signed_url(media["path"])}
            for media in pending_artifacts_for_job_owner(user_id, job_id)
        ]
    item["download_url"] = item["results"][0]["download_url"] if item["results"] else None
    return item


@app.get("/api/health")
async def health():
    cloud_ready = all((settings.supabase_url, settings.supabase_anon_key, settings.supabase_service_role_key, settings.database_url))
    return {"app": "UPAI", "status": "ready" if cloud_ready else "setup_required", "cloud_configured": cloud_ready}


@app.get("/api/config")
async def public_config():
    ffmpeg_ready = bool(shutil.which(settings.ffmpeg_path) or Path(settings.ffmpeg_path).is_file())
    ffprobe_ready = bool(shutil.which(settings.ffprobe_path) or Path(settings.ffprobe_path).is_file())
    cloud_ready = all((settings.supabase_url, settings.supabase_anon_key, settings.supabase_service_role_key, settings.database_url))
    voice_configured = bool(settings.voicestudio_url and settings.omnivoice_api_key)
    runway_configured = bool(settings.runway_api_key)
    return {"app": "UPAI", "supabase_url": settings.supabase_url, "supabase_anon_key": settings.supabase_anon_key, "cloud_configured": cloud_ready, "daily_credits": settings.daily_credits, "credit_pack_credits_per_usd": credits.PACK_CREDITS_PER_USD, "credit_pack_amounts_usd": credits.PACK_AMOUNTS_USD, "edit_credit_cost": settings.edit_credit_cost, "ffmpeg_configured": ffmpeg_ready, "ffprobe_configured": ffprobe_ready, "providers": capabilities(), "voice_configured": voice_configured, "voice_profiles_configured": voice_configured or runway_configured, "runway_audio_configured": bool(settings.runway_api_key and settings.runway_audio_config), "runway_voice_configured": runway_configured, "storyboard_configured": bool(settings.openai_api_key and settings.storyboard_model and settings.moderation_url), "public_media_enabled": bool(settings.public_url and settings.media_signing_key), "video_credit_cost_per_5s": settings.video_credit_cost_per_5s, "voice_credit_cost": settings.voice_credit_cost, "edit_credit_cost": settings.edit_credit_cost}


@app.get("/api/credits")
async def get_credits(user_id: User):
    return credits.balance(user_id)


@app.get("/api/credits/packs")
async def quote_credit_pack(amount_usd: int = Query(ge=5, le=200)):
    pack = credits.pack_credits(amount_usd)
    if pack is None:
        raise HTTPException(422, "Choisissez un montant proposé par le calculateur de crédits UPAI.")
    return {"amount_usd": amount_usd, "credits": pack, "tier": credits.pack_tier(amount_usd), "purchase_enabled": False}


@app.get("/api/providers")
async def get_providers(_user_id: User):
    return capabilities()


@app.post("/api/memory/assets")
async def memory_index_asset(request: AssetIndexRequest, user_id: User):
    try:
        return index_asset(user_id, request)
    except ValueError as exc:
        raise HTTPException(403, str(exc)) from exc


@app.post("/api/memory/search")
async def memory_search(request: AssetSearchRequest, user_id: User):
    return {"assets": search_assets(user_id, request)}


@app.get("/api/memory/assets/{asset_id}")
async def memory_get_asset(asset_id: UUID, user_id: User):
    asset = get_asset(user_id, str(asset_id))
    if not asset:
        raise HTTPException(404, "Actif mémoire introuvable.")
    return asset


@app.post("/api/memory/reuse/evaluate")
async def memory_evaluate(request: ReuseEvaluateRequest, user_id: User):
    return evaluate_reuse(user_id, request)


@app.delete("/api/memory/assets/{asset_id}")
async def memory_revoke_asset(asset_id: UUID, user_id: User):
    if not revoke_asset(user_id, str(asset_id)):
        raise HTTPException(404, "Actif mémoire introuvable.")
    return {"id": asset_id, "active": False, "rights_status": "revoked"}


@app.post("/api/storyboard")
async def create_storyboard(request: StoryboardRequest, user_id: User):
    _verify_project_owner(user_id, request.project_id)
    try:
        shots = await generate_storyboard(request)
    except ModerationError as exc:
        raise HTTPException(400, str(exc)) from exc
    except StoryboardBlocked as exc:
        raise HTTPException(400, str(exc)) from exc
    except StoryboardUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except StoryboardProviderError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"shots": shots}


async def _admin_auth_users(page: int) -> tuple[list[dict], int, bool]:
    per_page = 100
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            response = await client.get(
                f"{settings.supabase_url}/auth/v1/admin/users",
                params={"page": page, "per_page": per_page},
                headers={
                    "apikey": settings.supabase_service_role_key,
                    "Authorization": f"Bearer {settings.supabase_service_role_key}",
                },
            )
        if response.status_code != 200:
            raise HTTPException(status_code=503, detail="Liste des comptes indisponible.")
        payload = response.json()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Service Auth indisponible.") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("users"), list):
        raise HTTPException(status_code=503, detail="Réponse Auth invalide.")
    users = [user for user in payload["users"] if isinstance(user, dict) and isinstance(user.get("id"), str)]
    total, has_more = _admin_pagination(response.headers, page, per_page, payload)
    return users, total, has_more


def _admin_pagination(headers, page: int, per_page: int, payload: dict) -> tuple[int, bool]:
    total = payload.get("total")
    if isinstance(total, bool) or not isinstance(total, int):
        try:
            total = int(headers.get("x-total-count", ""))
        except (TypeError, ValueError):
            raise HTTPException(status_code=503, detail="Métadonnées de pagination Auth manquantes.")
    if total < 0:
        raise HTTPException(status_code=503, detail="Total de comptes Auth invalide.")

    next_page = payload.get("nextPage")
    if "nextPage" in payload:
        if next_page is None:
            return total, False
        if isinstance(next_page, int) and not isinstance(next_page, bool):
            return total, next_page > page
        raise HTTPException(status_code=503, detail="Page suivante Auth invalide.")

    link_header = headers.get("link", "")
    for url, relation in re.findall(r'<([^>]+)>\s*;\s*rel="?([a-z]+)"?', link_header, re.IGNORECASE):
        if relation.lower() != "next":
            continue
        raw_page = parse_qs(urlparse(url).query).get("page", [""])[0]
        try:
            return total, int(raw_page) > page
        except ValueError:
            raise HTTPException(status_code=503, detail="Lien de pagination Auth invalide.")
    return total, page * per_page < total


@app.get("/api/admin/overview")
async def admin_overview(user_id: User, page: int = Query(default=1, ge=1, le=100000)):
    if not credits.is_admin(user_id):
        raise HTTPException(status_code=403, detail="Accès administrateur requis.")
    users, total, has_more = await _admin_auth_users(page)
    user_ids = [user["id"] for user in users]
    wallets: list[dict] = []
    admin_ids: list[str] = []
    with closing(connect()) as db:
        if user_ids:
            markers = ",".join("?::uuid" for _ in user_ids)
            wallets = [
                {**row, "user_id": str(row["user_id"])}
                for row in db.execute(
                    f"SELECT user_id,balance,daily_balance,paid_balance,renewed_on FROM public.credit_wallets WHERE user_id IN ({markers})",
                    user_ids,
                ).fetchall()
            ]
            admin_ids = [
                str(row["user_id"])
                for row in db.execute(
                    f"SELECT user_id FROM public.user_roles WHERE role='admin' AND user_id IN ({markers})",
                    user_ids,
                ).fetchall()
            ]
        jobs_page = db.execute(
            "SELECT id,user_id,provider,state,progress,cost,error,created_at FROM upai_backend.jobs ORDER BY created_at DESC LIMIT 100"
        ).fetchall()
        events = db.execute(
            "SELECT id,user_id,action,detail,created_at FROM public.security_events ORDER BY created_at DESC LIMIT 100"
        ).fetchall()
        storage = db.execute(
            "SELECT COALESCE(SUM(CASE WHEN metadata->>'size' ~ '^[0-9]+$' THEN (metadata->>'size')::bigint ELSE 0 END),0)::bigint AS bytes FROM storage.objects WHERE bucket_id=?",
            (settings.media_bucket,),
        ).fetchone()
    return {
        "users": [
            {"id": user["id"], "email": user.get("email"), "created_at": user.get("created_at")}
            for user in users
        ],
        "wallets": wallets,
        "admin_user_ids": admin_ids,
        "jobs": jobs_page,
        "events": events,
        "stored_bytes": int(storage["bytes"] if storage else 0),
        "user_page": page,
        "user_count": total,
        "has_more_users": has_more,
    }


@app.patch("/api/admin/users/{target_id}/role")
async def admin_update_role(target_id: UUID, request: AdminRoleUpdate, user_id: User):
    try:
        credits.set_admin_role(user_id, str(target_id), request.is_admin)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "is_admin": request.is_admin}


@app.post("/api/admin/users/{target_id}/credits")
async def admin_change_credits(target_id: UUID, request: AdminCreditAdjustment, user_id: User):
    try:
        balance = credits.admin_adjust_credits(user_id, str(target_id), request.delta)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return balance


@app.get("/api/settings")
async def get_settings(user_id: User):
    with closing(connect()) as db:
        row = db.execute("SELECT settings FROM public.user_settings WHERE user_id=?::uuid", (user_id,)).fetchone()
    if row:
        return row["settings"]
    return UserSettings().model_dump()


@app.put("/api/settings")
async def update_settings(req: UserSettings, user_id: User):
    data = req.model_dump()
    with credits.transaction() as db:
        db.execute("INSERT INTO public.user_settings(user_id,settings,updated_at) VALUES(?::uuid,?::jsonb,NOW()) ON CONFLICT(user_id) DO UPDATE SET settings=excluded.settings,updated_at=excluded.updated_at", (user_id, json.dumps(data, ensure_ascii=False)))
    return data


@app.post("/api/uploads")
async def upload_media(user_id: User, file: UploadFile = File(...), project_id: str | None = Form(default=None)):
    try:
        content = await file.read(settings.max_upload_bytes + 1)
        validate_upload(file.filename or "upload", file.content_type or "application/octet-stream", content)
        await moderate_image(content, file.content_type or "")
        _verify_project_owner(user_id, project_id)
        content_type = file.content_type or "application/octet-stream"
        duration_seconds = await probe_video_duration(content, file.filename or "upload") if content_type.startswith("video/") else None
        media = save_upload(user_id, file.filename or "upload", content_type, content, project_id, duration_seconds)
    except ModerationError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(503, "FFPROBE_PATH est introuvable. Installe FFmpeg/FFprobe ou configure son chemin dans .env.") from exc
    return {"id": media["id"], "file_name": media["file_name"], "mime_type": media["mime_type"], "byte_size": media["byte_size"], "duration_seconds": media["duration_seconds"]}


@app.get("/api/media")
async def get_media(
    user_id: User,
    cursor: str | None = Query(default=None, max_length=512),
    limit: int = Query(default=100, ge=1, le=200),
):
    try:
        items, next_cursor = media_list(user_id, limit=limit, cursor=cursor)
    except ValueError as exc:
        raise HTTPException(400, "Curseur de bibliothèque invalide.") from exc
    for item in items:
        item["download_url"] = create_signed_url(item.pop("path"))
    return {"items": items, "next_cursor": next_cursor}


@app.get("/api/media/{media_id}")
async def download_media(media_id: str, user_id: User):
    item = media_for_owner(user_id, media_id)
    if not item:
        raise HTTPException(404, "Média introuvable.")
    return Response(read_media(item), media_type=item["mime_type"], headers={"Content-Disposition": f'attachment; filename="{item["file_name"]}"'})


@app.post("/api/assemble")
async def assemble_project(req: AssemblyRequest, user_id: User):
    _verify_project_owner(user_id, req.project_id)
    extension = "." + req.format
    mime = {"mp4": "video/mp4", "webm": "video/webm", "gif": "image/gif"}[req.format]
    with closing(connect()) as db:
        preferences = db.execute("SELECT settings FROM public.user_settings WHERE user_id=?::uuid", (user_id,)).fetchone()
    watermark_enabled = bool(preferences["settings"].get("watermark_enabled")) if preferences and isinstance(preferences["settings"], dict) else False
    watermark_logo = ROOT / "assets" / "upai-logo.png" if watermark_enabled else None
    try:
        with tempfile.TemporaryDirectory(prefix="upai-export-") as directory:
            clips = []
            for index, clip in enumerate(req.clips):
                item = media_for_owner(user_id, clip.media_id)
                if not item:
                    raise HTTPException(404, "Un média du montage est introuvable.")
                if clip.track == "video" and not (item["mime_type"].startswith("video/") or item["mime_type"].startswith("image/")):
                    raise HTTPException(400, "La piste vidéo attend un fichier vidéo ou une image.")
                if clip.track != "video" and not item["mime_type"].startswith(("audio/", "video/")):
                    raise HTTPException(400, "Une piste son attend un fichier audio ou une vidéo avec piste audio.")
                suffix = Path(item["file_name"]).suffix or ".bin"
                source = Path(directory) / f"{index:03d}{suffix}"
                source.write_bytes(read_media(item))
                clips.append({**clip.model_dump(), "path": str(source), "mime_type": item["mime_type"]})
            target = Path(directory) / ("upai-export" + extension)
            await assemble(clips, target, width=req.width, height=req.height, fps=req.fps, bitrate=req.bitrate, export_format=req.format, watermark_logo=watermark_logo)
            duration_seconds = max(clip.start + clip.duration for clip in req.clips)
            media = save_upload(user_id, target.name, mime, target.read_bytes(), req.project_id, duration_seconds if mime.startswith("video/") else None)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(503, "FFmpeg n’est pas installé ou FFMPEG_PATH est invalide.") from exc
    return {"id": media["id"], "download_url": f"/api/media/{media['id']}", "file_name": media["file_name"]}


@app.get("/api/public/media/{media_id}")
async def provider_media(media_id: str, token: str = Query(..., max_length=2048)):
    item = validate_media_token(token, media_id)
    if not item:
        raise HTTPException(404, "Média introuvable ou lien expiré.")
    return Response(read_media(item), media_type=item["mime_type"], headers={"Content-Disposition": f'inline; filename="{item["file_name"]}"'})


def _configured_cost(value: int | None, env_name: str) -> int:
    if value is None:
        raise HTTPException(503, f"Configure {env_name} dans .env avant de lancer cette opération.")
    return value


def _video_cost(req: GenerationRequest, source_duration_seconds: float | None = None) -> int:
    output_duration = source_duration_seconds if req.mode in {"video-edit", "lipsync", "motion-control"} else req.duration
    output_blocks = max(1, math.ceil(output_duration / 5))
    unit_cost = _configured_cost(settings.video_credit_cost_per_5s, "UPAI_VIDEO_CREDIT_COST_PER_5S")
    return output_blocks * unit_cost * req.variants


def _avatar_estimated_duration(script: str) -> int:
    return max(5, min(300, math.ceil(len(script.strip()) / 15)))


def _verify_project_owner(user_id: str, project_id: str | None) -> None:
    if not project_id:
        return
    try:
        UUID(project_id)
    except ValueError as exc:
        raise HTTPException(404, "Projet introuvable.") from exc
    with closing(connect()) as db:
        row = db.execute("SELECT 1 FROM public.projects WHERE id=?::uuid AND user_id=?::uuid", (project_id, user_id)).fetchone()
    if not row:
        raise HTTPException(404, "Projet introuvable.")


def _luma_generation_for_media(user_id: str, media_id: str) -> str:
    with closing(connect()) as db:
        row = db.execute(
            "SELECT j.remote_id FROM media m JOIN jobs j ON j.id=m.job_id AND j.user_id=m.user_id "
            "WHERE m.id=? AND m.user_id=? AND m.mime_type LIKE 'video/%' "
            "AND j.provider='luma' AND j.state='completed' AND j.remote_id IS NOT NULL",
            (media_id, user_id),
        ).fetchone()
    try:
        return str(UUID(str(row["remote_id"]))) if row else ""
    except (ValueError, TypeError, KeyError):
        return ""


@app.post("/api/jobs")
async def create_job(req: GenerationRequest, user_id: User, idempotency_key: str | None = Query(default=None)):
    _verify_project_owner(user_id, req.project_id)
    if req.dynamic_mask_media_id or req.static_mask_media_id:
        if not capabilities().get("kling", {}).get("movement_mask"):
            raise HTTPException(503, "Configure KLING_IMAGE_MODEL=kling-v1 et les URL média signées pour utiliser le pinceau Kling.")
        for mask_id in (req.dynamic_mask_media_id, req.static_mask_media_id):
            if not mask_id:
                continue
            mask_item = media_for_owner(user_id, mask_id)
            if not mask_item:
                raise HTTPException(404, "Le masque est introuvable dans cet espace.")
            if not mask_item["mime_type"].startswith("image/"):
                raise HTTPException(400, "Le masque doit être une image.")
    source_duration_seconds = None
    if req.source_media_id:
        source_item = media_for_owner(user_id, req.source_media_id)
        if not source_item:
            raise HTTPException(404, "La vidéo source est introuvable dans cet espace.")
        if not source_item["mime_type"].startswith("video/"):
            raise HTTPException(400, "Le média source doit être une vidéo.")
        source_duration_seconds = source_item.get("duration_seconds")
        if source_duration_seconds is None:
            try:
                source_duration_seconds = await probe_video_duration(read_media(source_item), source_item["file_name"])
            except FileNotFoundError as exc:
                raise HTTPException(503, "FFPROBE_PATH est introuvable. Configure FFmpeg/FFprobe pour mesurer la vidéo source.") from exc
            except ProviderError as exc:
                raise HTTPException(400, str(exc)) from exc
            update_media_duration(user_id, req.source_media_id, source_duration_seconds)
    if req.mode == "lipsync":
        if source_duration_seconds is None or not 3 <= float(source_duration_seconds) <= 30:
            raise HTTPException(400, "La vidéo de performance Runway doit durer entre 3 et 30 secondes.")
        character = media_for_owner(user_id, req.character_media_id or "")
        if not character:
            raise HTTPException(404, "Le média du personnage est introuvable dans cet espace.")
        if not (character["mime_type"].startswith("image/") or character["mime_type"].startswith("video/")):
            raise HTTPException(400, "Le média du personnage doit être une image ou une vidéo.")
        if req.character_media_id == req.source_media_id:
            raise HTTPException(400, "Choisissez deux médias distincts pour le personnage et la performance.")
    if req.mode == "motion-control":
        max_duration = 10 if req.character_orientation == "image" else 30
        if source_duration_seconds is None or not 3 <= float(source_duration_seconds) <= max_duration:
            raise HTTPException(400, f"La vidéo de mouvement doit durer entre 3 et {max_duration} secondes pour cette orientation.")
        character = media_for_owner(user_id, req.start_media_id or "")
        if not character or not character["mime_type"].startswith("image/"):
            raise HTTPException(400, "Le personnage doit être une image chargée dans cet espace.")
    if req.prompt.strip():
        try:
            await moderate_text(req.prompt + "\n" + req.negative_prompt)
        except ModerationError as exc:
            raise HTTPException(400, str(exc)) from exc
    key = idempotency_key or req.request_key
    request = req.model_dump()
    if req.provider == "luma" and req.mode == "extend":
        source_generation_id = _luma_generation_for_media(user_id, req.source_media_id or "")
        if not source_generation_id:
            raise HTTPException(400, "Luma prolonge uniquement une vidéo terminée par Luma dans cet espace.")
        request["source_generation_id"] = source_generation_id
    try:
        with credits.transaction() as db:
            job, fresh = credits.reserve_in_transaction(db, user_id, key, req.provider, _video_cost(req, source_duration_seconds), request)
    except ValueError as exc:
        raise HTTPException(402, str(exc)) from exc
    if fresh:
        await jobs.enqueue(job["id"])
    return {"job": _owner_job(user_id, job["id"]), "fresh": fresh, "cost": job["cost"]}


@app.post("/api/avatar/jobs")
async def create_avatar_job(req: AvatarVideoRequest, user_id: User, idempotency_key: str | None = Query(default=None)):
    _verify_project_owner(user_id, req.project_id)
    if not settings.runway_api_key:
        raise HTTPException(503, "Configure RUNWAY_API_KEY pour créer une vidéo avatar.")
    try:
        await moderate_text(req.script)
    except ModerationError as exc:
        raise HTTPException(400, str(exc)) from exc
    request = req.model_dump()
    request["modality"] = "avatar"
    request["estimated_duration_seconds"] = _avatar_estimated_duration(req.script)
    if req.voice_profile_id:
        with closing(connect()) as db:
            profile = db.execute(
                "SELECT provider_voice_id,provider FROM voice_profiles WHERE id=? AND user_id=? AND state='ready'",
                (req.voice_profile_id, user_id),
            ).fetchone()
        if not profile or profile["provider"] != "runway" or not profile["provider_voice_id"]:
            raise HTTPException(404, "Choisissez un profil vocal Runway prêt dans cet espace.")
        request["voice_id"] = profile["provider_voice_id"]
    unit_cost = _configured_cost(settings.video_credit_cost_per_5s, "UPAI_VIDEO_CREDIT_COST_PER_5S")
    cost = max(1, math.ceil(request["estimated_duration_seconds"] / 5)) * unit_cost
    key = idempotency_key or req.request_key
    try:
        with credits.transaction() as db:
            job, fresh = credits.reserve_in_transaction(db, user_id, key, "runway", cost, request)
    except ValueError as exc:
        raise HTTPException(402, str(exc)) from exc
    if fresh:
        await jobs.enqueue(job["id"])
    return {"job": _owner_job(user_id, job["id"]), "fresh": fresh, "cost": job["cost"], "estimated_duration_seconds": request["estimated_duration_seconds"]}


@app.post("/api/audio/jobs")
async def create_audio_job(req: AudioRequest, user_id: User, idempotency_key: str | None = Query(default=None)):
    _verify_project_owner(user_id, req.project_id)
    try:
        await moderate_text(req.text)
    except ModerationError as exc:
        raise HTTPException(400, str(exc)) from exc
    key = idempotency_key or req.request_key
    request = {**req.model_dump(), "modality": "audio"}
    profile_provider = None
    if req.voice_id:
        with closing(connect()) as db:
            profile = db.execute("SELECT provider_voice_id,provider FROM voice_profiles WHERE id=? AND user_id=? AND state='ready'", (req.voice_id, user_id)).fetchone()
        if not profile:
            raise HTTPException(404, "Voix UPAI introuvable ou encore en préparation.")
        profile_provider = profile["provider"]
        request["voice_id"] = profile["provider_voice_id"]
        request["voice_provider"] = profile_provider
        if profile_provider == "runway" and not settings.runway_api_key:
            raise HTTPException(503, "Configure RUNWAY_API_KEY pour utiliser ce profil vocal.")
        if profile_provider == "voicestudio" and not (settings.voicestudio_url and settings.omnivoice_api_key):
            raise HTTPException(503, "Configure VoiceStudio pour utiliser ce profil vocal.")
    use_runway = bool(settings.runway_api_key and (
        (req.kind == "voice" and (profile_provider == "runway" or (not req.voice_id and settings.runway_audio_config)))
        or (req.kind in {"music", "sfx"} and settings.runway_audio_config)
    ))
    provider_name = "runway" if use_runway else "voicestudio"
    unit_cost = _configured_cost(settings.voice_credit_cost, "UPAI_VOICE_CREDIT_COST")
    cost = unit_cost * max(1, (req.duration + 4) // 5)
    try:
        with credits.transaction() as db:
            job, fresh = credits.reserve_in_transaction(db, user_id, key, provider_name, cost, request)
    except ValueError as exc:
        raise HTTPException(402, str(exc)) from exc
    if fresh:
        await jobs.enqueue(job["id"])
    return {"job": _owner_job(user_id, job["id"]), "fresh": fresh, "cost": job["cost"]}


@app.post("/api/subtitles/jobs")
async def create_subtitle_job(req: SubtitleRequest, user_id: User):
    unit_cost = _configured_cost(settings.voice_credit_cost, "UPAI_VOICE_CREDIT_COST")
    if not settings.voicestudio_url or not settings.omnivoice_api_key:
        raise HTTPException(503, "Configure VoiceStudio pour créer les sous-titres.")
    media = media_for_owner(user_id, req.media_id)
    if not media:
        raise HTTPException(404, "Média introuvable dans cet espace.")
    if not (media["mime_type"].startswith("video/") or media["mime_type"].startswith("audio/")):
        raise HTTPException(400, "Choisissez un fichier audio ou vidéo.")
    project_id = req.project_id or media.get("project_id")
    _verify_project_owner(user_id, project_id)
    request = {**req.model_dump(), "project_id": project_id, "modality": "subtitle"}
    try:
        with credits.transaction() as db:
            job, fresh = credits.reserve_in_transaction(db, user_id, req.request_key, "voicestudio_subtitles", unit_cost, request)
    except ValueError as exc:
        raise HTTPException(402, str(exc)) from exc
    if fresh:
        await jobs.enqueue(job["id"])
    return {"job": _owner_job(user_id, job["id"]), "fresh": fresh, "cost": job["cost"]}


@app.post("/api/edit/jobs")
async def create_media_edit_job(req: MediaEditRequest, user_id: User):
    unit_cost = _configured_cost(settings.edit_credit_cost, "UPAI_EDIT_CREDIT_COST")
    media = media_for_owner(user_id, req.media_id)
    if not media:
        raise HTTPException(404, "Vidéo introuvable dans cet espace.")
    if not media["mime_type"].startswith("video/"):
        raise HTTPException(400, "Choisissez un fichier vidéo.")
    project_id = req.project_id or media.get("project_id")
    _verify_project_owner(user_id, project_id)
    request = {**req.model_dump(), "project_id": project_id, "modality": "edit"}
    try:
        with credits.transaction() as db:
            job, fresh = credits.reserve_in_transaction(
                db, user_id, req.request_key, "ffmpeg", unit_cost, request
            )
    except ValueError as exc:
        raise HTTPException(402, str(exc)) from exc
    if fresh:
        await jobs.enqueue(job["id"])
    return {"job": _owner_job(user_id, job["id"]), "fresh": fresh, "cost": job["cost"]}


@app.get("/api/voices")
async def list_voice_profiles(user_id: User):
    with closing(connect()) as db:
        rows = [dict(row) for row in db.execute("SELECT id,provider,provider_voice_id,name,source,state,created_at FROM voice_profiles WHERE user_id=? ORDER BY created_at DESC", (user_id,)).fetchall()]
    if settings.runway_api_key:
        from .runway_audio import get_voice

        for row in rows:
            if row["provider"] != "runway" or row["state"] in {"ready", "failed", "deleted"}:
                continue
            try:
                remote = await get_voice(row["provider_voice_id"])
                row["state"] = str(remote.get("status") or row["state"]).lower()
                with credits.transaction() as db:
                    db.execute("UPDATE voice_profiles SET state=? WHERE id=? AND user_id=?", (row["state"],row["id"],user_id))
            except ProviderError:
                pass
    return [{key: row[key] for key in ("id", "provider", "name", "source", "state", "created_at")} for row in rows]


@app.post("/api/voices")
async def create_voice_profile(req: VoiceProfileRequest, user_id: User):
    unit_cost = _configured_cost(settings.voice_credit_cost, "UPAI_VOICE_CREDIT_COST")
    voice_configured = bool(settings.voicestudio_url and settings.omnivoice_api_key)
    provider = "voicestudio" if voice_configured else "runway" if settings.runway_api_key else None
    if not provider:
        raise HTTPException(503, "Configure VoiceStudio ou RUNWAY_API_KEY pour créer ou cloner une voix.")
    if req.source == "design":
        try:
            await moderate_text(req.prompt)
        except ModerationError as exc:
            raise HTTPException(400, str(exc)) from exc
    sample = None
    if req.source == "clone":
        sample = media_for_owner(user_id, req.reference_media_id or "")
        if not sample or not sample["mime_type"].startswith("audio/"):
            raise HTTPException(400, "Sélectionnez un échantillon audio de votre bibliothèque.")
        if provider == "runway" and (not settings.public_url or not settings.media_signing_key):
            raise HTTPException(503, "Configure UPAI_PUBLIC_URL et UPAI_MEDIA_SIGNING_KEY pour transmettre l’échantillon à Runway.")
    request = {**req.model_dump(), "modality": "voice_profile"}
    try:
        with credits.transaction() as db:
            job, fresh = credits.reserve_in_transaction(db, user_id, req.request_key, f"{provider}_voice", unit_cost, request)
    except ValueError as exc:
        raise HTTPException(402, str(exc)) from exc
    if fresh:
        await jobs.enqueue(job["id"])
    return {"job": _owner_job(user_id, job["id"]), "fresh": fresh, "cost": job["cost"]}


@app.get("/api/jobs")
async def list_jobs(user_id: User):
    with closing(connect()) as db:
        rows = db.execute("SELECT id FROM jobs WHERE user_id=? ORDER BY created_at DESC LIMIT 100", (user_id,)).fetchall()
    return [_owner_job(user_id, row["id"]) for row in rows]


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str, user_id: User):
    return _owner_job(user_id, job_id)


@app.get("/api/jobs/{job_id}/artifacts/{media_id}")
async def download_reconciliation_artifact(job_id: str, media_id: str, user_id: User):
    item = next((row for row in pending_artifacts_for_job_owner(user_id, job_id) if row.get("id") == media_id), None)
    if not item:
        raise HTTPException(404, "Média de rapprochement introuvable.")
    content = download_object(item["path"])
    return Response(content, media_type=item["mime_type"], headers={"Content-Disposition": f'attachment; filename="{item["file_name"]}"'})


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str, user_id: User):
    _owner_job(user_id, job_id)

    async def event_stream():
        previous = None
        while True:
            item = _owner_job(user_id, job_id)
            payload = {key: item[key] for key in ("id", "state", "progress", "cost", "error", "download_url", "results", "updated_at")}
            serialized = json.dumps(payload, ensure_ascii=False)
            if serialized != previous:
                yield f"event: status\ndata: {serialized}\n\n"
                previous = serialized
            if item["state"] in {"completed", "failed", "reconciliation"}:
                break
            await asyncio.sleep(1.5)

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/projects")
async def list_projects(
    user_id: User,
    cursor: str | None = Query(default=None, max_length=512),
    limit: int = Query(default=50, ge=1, le=100),
):
    try:
        cursor_values = decode_stable_cursor(cursor) if cursor is not None else None
    except ValueError as exc:
        raise HTTPException(400, "Curseur de projets invalide.") from exc
    cursor_filter = " AND (EXTRACT(EPOCH FROM updated_at),id) < (?,?::uuid)" if cursor_values else ""
    params: tuple = (user_id, *(cursor_values or ()), limit + 1)
    with closing(connect()) as db:
        rows = db.execute(
            "SELECT id,title AS name,document,revision AS version,EXTRACT(EPOCH FROM updated_at) AS updated_at "
            f"FROM public.projects WHERE user_id=?::uuid{cursor_filter} ORDER BY updated_at DESC,id DESC LIMIT ?",
            params,
        ).fetchall()
    has_more = len(rows) > limit
    items = [dict(row) for row in rows[:limit]]
    next_cursor = encode_stable_cursor(items[-1]["updated_at"], items[-1]["id"]) if has_more and items else None
    return {"items": items, "next_cursor": next_cursor}


@app.post("/api/projects")
async def save_project(req: ProjectInput, user_id: User, project_id: str | None = Query(default=None)):
    _verify_project_owner(user_id, project_id)
    with credits.transaction() as db:
        doc = json.dumps(req.document, ensure_ascii=False)
        if project_id:
            row = db.execute("UPDATE public.projects SET title=?,document=?::jsonb WHERE id=?::uuid AND user_id=?::uuid RETURNING id,title,document,revision,EXTRACT(EPOCH FROM updated_at) AS updated_at", (req.name.strip(), doc, project_id, user_id)).fetchone()
            if not row:
                raise HTTPException(404, "Projet introuvable.")
        else:
            saved_id = new_id()
            row = db.execute("INSERT INTO public.projects(id,user_id,title,document) VALUES(?::uuid,?::uuid,?,?::jsonb) RETURNING id,title,document,revision,EXTRACT(EPOCH FROM updated_at) AS updated_at", (saved_id, user_id, req.name.strip(), doc)).fetchone()
            db.execute("INSERT INTO public.project_versions(project_id,user_id,title,document,revision) VALUES(?::uuid,?::uuid,?,?::jsonb,?)", (saved_id, user_id, req.name.strip(), doc, row["revision"]))
    return {**dict(row), "name": row["title"], "version": row["revision"]}


@app.get("/api/projects/{project_id}/versions")
async def project_versions(project_id: str, user_id: User):
    _verify_project_owner(user_id, project_id)
    with closing(connect()) as db:
        if not db.execute("SELECT 1 FROM public.projects WHERE id=?::uuid AND user_id=?::uuid", (project_id, user_id)).fetchone():
            raise HTTPException(404, "Projet introuvable.")
        rows = db.execute("SELECT revision AS version,title,document,EXTRACT(EPOCH FROM created_at) AS created_at FROM public.project_versions WHERE project_id=?::uuid AND user_id=?::uuid ORDER BY revision DESC,created_at DESC", (project_id, user_id)).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/projects/{project_id}/export")
async def export_project(project_id: str, user_id: User):
    _verify_project_owner(user_id, project_id)
    with closing(connect()) as db:
        project = db.execute("SELECT id,title AS name,document,revision AS version,updated_at FROM public.projects WHERE id=?::uuid AND user_id=?::uuid", (project_id, user_id)).fetchone()
        if project is None:
            raise HTTPException(404, "Projet introuvable.")
    document = project["document"]
    referenced = _project_media_references(document)
    owned: dict[str, dict] = {}
    if referenced:
        reference_ids = sorted(referenced)
        with closing(connect()) as db:
            for start in range(0, len(reference_ids), 200):
                chunk = reference_ids[start : start + 200]
                placeholders = ",".join("?" for _ in chunk)
                rows = db.execute(
                    "SELECT id,storage_path AS path,name AS file_name,mime_type,size_bytes AS byte_size FROM public.media "
                    f"WHERE user_id=?::uuid AND id::text IN ({placeholders})",
                    (user_id, *chunk),
                ).fetchall()
                owned.update({str(row["id"]): row for row in rows})
    missing = referenced - owned.keys()
    if missing:
        raise HTTPException(409, "Une référence média du projet est absente ou inaccessible; l’export serait incomplet.")

    folder = settings.data_dir / "exports"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix="upai-project-", suffix=".zip", dir=folder, delete=False) as temporary:
        archive_path = Path(temporary.name)
    manifest = {"app": "UPAI", "project_id": project_id, "name": project["name"], "version": project["version"], "media": []}
    try:
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            updated_at = project["updated_at"].isoformat() if hasattr(project["updated_at"], "isoformat") else project["updated_at"]
            archive.writestr("project.json", json.dumps({"name": project["name"], "version": project["version"], "updated_at": updated_at, "document": document}, ensure_ascii=False, indent=2))
            for media_id in sorted(referenced):
                item = owned[media_id]
                safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(item["file_name"]).name)[:120] or "media"
                archive_name = f"media/{media_id}_{safe_name}"
                try:
                    archive.writestr(archive_name, download_object(item["path"]))
                except RuntimeError as exc:
                    raise HTTPException(409, "Un média du projet est introuvable; l’export est incomplet.") from exc
                manifest["media"].append({"id": media_id, "path": archive_name, "mime_type": item["mime_type"], "byte_size": item["byte_size"]})
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    except Exception:
        archive_path.unlink(missing_ok=True)
        raise
    safe_project_name = re.sub(r"[^A-Za-z0-9_-]", "-", project["name"]).strip("-")[:60] or "projet"
    return FileResponse(archive_path, media_type="application/zip", filename=f"UPAI-{safe_project_name}.zip", background=BackgroundTask(archive_path.unlink, missing_ok=True))


_PROJECT_MEDIA_SCALAR_KEYS = {
    "mediaId", "media_id", "start_media_id", "end_media_id", "source_media_id",
    "character_media_id", "mask_media_id", "reference_media_id", "referenceMediaId",
}
_PROJECT_MEDIA_LIST_KEYS = {"lockedAssets", "locked_assets", "mediaIds", "media_ids", "reference_media_ids", "referenceMediaIds"}


def _project_media_references(document) -> set[str]:
    references: set[str] = set()

    def collect(value, key: str | None = None) -> None:
        if isinstance(value, dict):
            for child_key, child in value.items():
                collect(child, child_key)
        elif isinstance(value, list):
            for child in value:
                if key in _PROJECT_MEDIA_LIST_KEYS and isinstance(child, str):
                    if child.strip():
                        references.add(child)
                else:
                    collect(child, key)
        elif isinstance(value, str) and key in _PROJECT_MEDIA_SCALAR_KEYS and value.strip():
            references.add(value)

    collect(document)
    return references


@app.get("/", response_class=HTMLResponse)
async def index():
    return (ROOT / "index.html").read_text(encoding="utf-8")


@app.get("/confidentialite", response_class=HTMLResponse)
async def privacy_page():
    return (ROOT / "index.html").read_text(encoding="utf-8")


app.mount("/assets", StaticFiles(directory=ROOT / "assets"), name="assets")
