from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
import tempfile
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator
from urllib.parse import quote

import httpx

from .config import settings


class CloudConnection:
    """Small SQL adapter used by the synchronous worker and API code."""

    def __init__(self):
        if not settings.database_url:
            raise RuntimeError("Configure UPAI_DATABASE_URL avec l’URL PostgreSQL du projet Cloud.")
        if not settings.supabase_service_role_key:
            raise RuntimeError("Configure SUPABASE_SERVICE_ROLE_KEY côté serveur pour le stockage privé.")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError("Installe les dépendances de UPAI avec pip install -r requirements.txt.") from exc
        self.raw = psycopg.connect(
            settings.database_url,
            row_factory=dict_row,
            autocommit=True,
            connect_timeout=10,
        )
        self.raw.execute("SET search_path TO upai_backend, public")

    def execute(self, sql: str, params=()):
        sql = sql.replace("?", "%s")
        return self.raw.execute(sql, params)

    def executescript(self, script: str) -> None:
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)

    def commit(self) -> None:
        self.raw.execute("COMMIT")

    def rollback(self) -> None:
        self.raw.execute("ROLLBACK")

    def close(self) -> None:
        self.raw.close()


def connect() -> CloudConnection:
    return CloudConnection()


@contextmanager
def transaction() -> Iterator[CloudConnection]:
    db = connect()
    try:
        db.execute("BEGIN")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def initialize() -> None:
    with closing(connect()) as db:
        required = db.execute("SELECT to_regclass('upai_backend.jobs') AS jobs, to_regclass('upai_backend.media') AS media, to_regclass('upai_backend.voice_profiles') AS voice_profiles, to_regclass('upai_backend.memory_assets') AS memory_assets").fetchone()
        wallet = db.execute("SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='credit_wallets' AND column_name='daily_balance') AS ready").fetchone()
        profile_provider = db.execute("SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='upai_backend' AND table_name='voice_profiles' AND column_name='provider') AS ready").fetchone()
        media_duration = db.execute("SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='upai_backend' AND table_name='media' AND column_name='duration_seconds') AS ready").fetchone()
        worker_claim = db.execute("SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='upai_backend' AND table_name='jobs' AND column_name='worker_claim_token') AND EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='upai_backend' AND table_name='jobs' AND column_name='worker_claim_until') AS ready").fetchone()
        bucket = db.execute("SELECT public FROM storage.buckets WHERE id=?", (settings.media_bucket,)).fetchone()
    if not required or not required["jobs"] or not required["media"] or not required["voice_profiles"] or not required["memory_assets"] or not wallet or not wallet["ready"] or not profile_provider or not profile_provider["ready"] or not media_duration or not media_duration["ready"] or not worker_claim or not worker_claim["ready"]:
        raise RuntimeError("Les migrations Cloud UPAI 0000 à 0012 doivent être appliquées avant le lancement.")
    if not bucket or bucket["public"]:
        raise RuntimeError("Le bucket upai-media doit exister et rester privé.")


def new_id() -> str:
    return str(uuid.uuid4())


def now() -> float:
    return time.time()


def json_dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def row_dict(row) -> dict | None:
    return dict(row) if row is not None else None


def _storage_headers(content_type: str | None = None) -> dict[str, str]:
    key = settings.supabase_service_role_key
    if not settings.supabase_url or not key:
        raise RuntimeError("Configure SUPABASE_URL et SUPABASE_SERVICE_ROLE_KEY pour le bucket privé.")
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def _object_url(path: str) -> str:
    if not settings.media_bucket or "/" not in path:
        raise ValueError("Chemin de média Cloud invalide.")
    return f"{settings.supabase_url}/storage/v1/object/{quote(settings.media_bucket, safe='')}/{quote(path, safe='/')}"


def upload_object(path: str, content: bytes, content_type: str) -> None:
    if len(content) > settings.max_upload_bytes:
        raise ValueError("Le média dépasse la limite de taille configurée.")
    try:
        response = httpx.post(
            _object_url(path),
            content=content,
            headers={**_storage_headers(content_type), "x-upsert": "false"},
            timeout=httpx.Timeout(120, connect=10),
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:
        detail = getattr(getattr(exc, "response", None), "text", "")
        raise RuntimeError(f"Écriture dans le bucket UPAI impossible. {detail[:240]}") from exc


def download_object(path: str) -> bytes:
    try:
        response = httpx.get(
            _object_url(path),
            headers=_storage_headers(),
            timeout=httpx.Timeout(120, connect=10),
        )
        response.raise_for_status()
        return response.content
    except httpx.HTTPError as exc:
        raise RuntimeError("Média Cloud inaccessible ou connexion au bucket interrompue.") from exc


def create_signed_url(path: str, expires_in: int = 3600) -> str:
    endpoint = f"{settings.supabase_url}/storage/v1/object/sign/{quote(settings.media_bucket, safe='')}/{quote(path, safe='/')}"
    try:
        response = httpx.post(
            endpoint,
            json={"expiresIn": max(60, min(expires_in, 3600))},
            headers=_storage_headers("application/json"),
            timeout=httpx.Timeout(20, connect=8),
        )
        response.raise_for_status()
        signed = response.json().get("signedURL")
        if not isinstance(signed, str) or not signed:
            raise RuntimeError("Le service Cloud n’a pas créé de lien temporaire.")
        if signed.startswith("http://") or signed.startswith("https://"):
            return signed
        if signed.startswith("/storage/v1/"):
            return f"{settings.supabase_url}{signed}"
        return f"{settings.supabase_url}/storage/v1{signed if signed.startswith('/') else '/' + signed}"
    except httpx.HTTPError as exc:
        raise RuntimeError("Lien temporaire du média impossible à créer.") from exc


def delete_object(path: str) -> None:
    try:
        response = httpx.delete(
            _object_url(path),
            headers=_storage_headers(),
            timeout=httpx.Timeout(30, connect=10),
        )
        response.raise_for_status()
    except httpx.HTTPError:
        # A cleanup failure must not erase the database error that triggered it.
        return


def media_for_owner(user_id: str, media_id: str) -> dict | None:
    from contextlib import closing

    with closing(connect()) as db:
        return row_dict(db.execute("SELECT * FROM media WHERE id=? AND user_id=?", (media_id, user_id)).fetchone())


def media_for_job_owner(user_id: str, job_id: str) -> list[dict]:
    from contextlib import closing

    with closing(connect()) as db:
        rows = db.execute(
            "SELECT id,user_id,job_id,path,file_name,mime_type,byte_size,duration_seconds,created_at FROM media WHERE job_id=? AND user_id=? ORDER BY created_at,id",
            (job_id, user_id),
        ).fetchall()
    return [dict(row) for row in rows]


def pending_artifacts_for_job_owner(user_id: str, job_id: str) -> list[dict]:
    from contextlib import closing

    with closing(connect()) as db:
        row = db.execute("SELECT artifacts_json FROM jobs WHERE id=? AND user_id=?", (job_id, user_id)).fetchone()
    if not row or not row["artifacts_json"]:
        return []
    try:
        value = json.loads(row["artifacts_json"])
    except (ValueError, TypeError):
        return []
    return value if isinstance(value, list) else []


def _safe_file_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", Path(name).name)[:120] or "media"


def _save_metadata(user_id: str, media_id: str, job_id: str | None, path: str, name: str, content_type: str, size: int, project_id: str | None = None, duration_seconds: float | None = None) -> dict:
    stamp = now()
    with transaction() as db:
        db.execute(
            "INSERT INTO media(id,user_id,project_id,job_id,path,file_name,mime_type,byte_size,duration_seconds,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (media_id, user_id, project_id, job_id, path, name, content_type, size, duration_seconds, stamp),
        )
        db.execute(
            "INSERT INTO public.media(id,user_id,project_id,job_id,kind,name,storage_path,mime_type,size_bytes) VALUES(?::uuid,?::uuid,?::uuid,NULL,?,?,?, ?,?)",
            (media_id, user_id, project_id, content_type.split("/", 1)[0], name, path, content_type, size),
        )
    return {"id": media_id, "user_id": user_id, "job_id": job_id, "path": path, "file_name": name, "mime_type": content_type, "byte_size": size, "duration_seconds": duration_seconds, "created_at": stamp}


def save_upload(user_id: str, name: str, content_type: str, content: bytes, project_id: str | None = None, duration_seconds: float | None = None) -> dict:
    media_id = new_id()
    safe_name = _safe_file_name(name)
    path = f"{user_id}/{media_id}_{safe_name}"
    upload_object(path, content, content_type)
    try:
        return _save_metadata(user_id, media_id, None, path, safe_name, content_type, len(content), project_id, duration_seconds)
    except Exception:
        delete_object(path)
        raise


def store_job_output(user_id: str, job_id: str, name: str, content_type: str, content: bytes, duration_seconds: float | None = None) -> dict:
    media_id = new_id()
    safe_name = _safe_file_name(name)
    path = f"{user_id}/{media_id}_{safe_name}"
    upload_object(path, content, content_type)
    return {"id": media_id, "user_id": user_id, "job_id": job_id, "path": path, "file_name": safe_name, "mime_type": content_type, "byte_size": len(content), "duration_seconds": duration_seconds, "created_at": now()}


def store_working_segment(user_id: str, job_id: str, segment_index: int, content: bytes) -> str:
    # Temporary FFmpeg inputs are local scratch files; durable media always lives in Cloud Storage.
    folder = Path(tempfile.gettempdir()) / "upai-work" / hashlib.sha256(user_id.encode()).hexdigest()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"upai-working-{job_id}-{segment_index:02d}.mp4"
    temporary = target.with_suffix(".mp4.part")
    temporary.write_bytes(content)
    os.replace(temporary, target)
    return str(target)


def read_media(item: dict) -> bytes:
    return download_object(item["path"])


def encode_stable_cursor(created_at: float, item_id: str) -> str:
    stamp = float(created_at)
    identifier = str(item_id)
    if not math.isfinite(stamp) or len(identifier) > 128:
        raise ValueError("Invalid media cursor values.")
    uuid.UUID(identifier)
    payload = json.dumps({"created_at": stamp, "id": identifier}, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def decode_stable_cursor(cursor: str) -> tuple[float, str]:
    if not cursor or len(cursor) > 512:
        raise ValueError("Invalid media cursor.")
    try:
        encoded = cursor.encode("ascii")
        payload = base64.b64decode(encoded + b"=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        value = json.loads(payload)
        stamp = float(value["created_at"])
        identifier = str(value["id"])
        if not math.isfinite(stamp) or len(identifier) > 128:
            raise ValueError("Invalid media cursor values.")
        uuid.UUID(identifier)
        return stamp, identifier
    except (KeyError, TypeError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("Invalid media cursor.") from exc


def media_list(user_id: str, *, limit: int = 100, cursor: str | None = None) -> tuple[list[dict], str | None]:
    from contextlib import closing

    if isinstance(limit, bool) or not 1 <= limit <= 200:
        raise ValueError("Media page size must be between 1 and 200.")
    cursor_values = decode_stable_cursor(cursor) if cursor is not None else None
    cursor_filter = " AND (m.created_at,m.id) < (?,?)" if cursor_values else ""
    params: tuple = (user_id, *(cursor_values or ()), limit + 1)
    with closing(connect()) as db:
        rows = db.execute(
            "SELECT m.id,m.file_name,m.mime_type,m.byte_size,m.duration_seconds,m.created_at,m.job_id,m.path,"
            "COALESCE(j.provider='luma' AND j.state='completed' AND j.remote_id ~* "
            "'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',false) AS luma_extendable "
            "FROM media m LEFT JOIN jobs j ON j.id=m.job_id AND j.user_id=m.user_id "
            f"WHERE m.user_id=?{cursor_filter} ORDER BY m.created_at DESC,m.id DESC LIMIT ?",
            params,
        ).fetchall()
    has_more = len(rows) > limit
    items = [dict(row) for row in rows[:limit]]
    next_cursor = encode_stable_cursor(items[-1]["created_at"], items[-1]["id"]) if has_more and items else None
    return items, next_cursor


def update_media_duration(user_id: str, media_id: str, duration_seconds: float) -> None:
    with transaction() as db:
        db.execute("UPDATE media SET duration_seconds=? WHERE id=? AND user_id=? AND mime_type LIKE 'video/%'", (duration_seconds, media_id, user_id))


def media_token(user_id: str, media_id: str, ttl: int = 600) -> str:
    if not settings.media_signing_key:
        raise ValueError("UPAI_MEDIA_SIGNING_KEY n’est pas configurée.")
    payload = json.dumps({"u": user_id, "m": media_id, "e": int(time.time()) + ttl}, separators=(",", ":")).encode()
    body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    sig = hmac.new(settings.media_signing_key.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def validate_media_token(token: str, media_id: str) -> dict | None:
    if not settings.media_signing_key or len(token) > 2048 or "." not in token:
        return None
    body, signature = token.rsplit(".", 1)
    expected = hmac.new(settings.media_signing_key.encode(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if payload.get("e", 0) < time.time() or payload.get("m") != media_id:
            return None
        item = media_for_owner(payload["u"], media_id)
        return item if item and item["user_id"] == payload["u"] else None
    except (ValueError, KeyError, TypeError):
        return None
