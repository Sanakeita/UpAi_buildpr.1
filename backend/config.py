from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _optional_credit_cost(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    value = int(raw)
    if value < 0:
        raise ValueError(f"{name} must be zero or a positive integer")
    return value


@dataclass(frozen=True)
class Settings:
    supabase_url: str = os.getenv("SUPABASE_URL", "").rstrip("/")
    supabase_anon_key: str = os.getenv("SUPABASE_ANON_KEY", "")
    supabase_service_role_key: str = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    database_url: str = os.getenv("UPAI_DATABASE_URL", "").strip()
    media_bucket: str = os.getenv("UPAI_MEDIA_BUCKET", "upai-media").strip()
    data_dir: Path = Path(os.getenv("UPAI_DATA_DIR", str(ROOT / "storage"))).resolve()
    daily_credits: int = 60
    max_upload_bytes: int = int(os.getenv("UPAI_MAX_UPLOAD_BYTES", str(50 * 1024 * 1024)))
    max_prompt_chars: int = int(os.getenv("UPAI_MAX_PROMPT_CHARS", "12000"))
    cors_origins: tuple[str, ...] = tuple(x.strip() for x in os.getenv("UPAI_CORS_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000").split(",") if x.strip())
    public_url: str = os.getenv("UPAI_PUBLIC_URL", "").rstrip("/")
    media_signing_key: str = os.getenv("UPAI_MEDIA_SIGNING_KEY", "")
    voice_credit_cost: int | None = _optional_credit_cost("UPAI_VOICE_CREDIT_COST")
    edit_credit_cost: int | None = _optional_credit_cost("UPAI_EDIT_CREDIT_COST")
    video_credit_cost_per_5s: int | None = _optional_credit_cost("UPAI_VIDEO_CREDIT_COST_PER_5S")
    kling_api_key: str = os.getenv("KLING_API_KEY", "")
    kling_base_url: str = os.getenv("KLING_BASE_URL", "https://api-singapore.klingai.com").rstrip("/")
    kling_image_model: str = os.getenv("KLING_IMAGE_MODEL", "kling-4.0").strip().lower()
    runway_api_key: str = os.getenv("RUNWAY_API_KEY", "")
    runway_base_url: str = os.getenv("RUNWAY_BASE_URL", "https://api.dev.runwayml.com/v1").rstrip("/")
    runway_version: str = os.getenv("RUNWAY_API_VERSION", "2024-11-06")
    runway_audio_config: str = os.getenv("RUNWAY_AUDIO_CONFIG", "")
    google_project_id: str = os.getenv("GOOGLE_CLOUD_PROJECT", "")
    google_location: str = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    google_output_uri: str = os.getenv("GOOGLE_VIDEO_OUTPUT_URI", "")
    luma_api_key: str = os.getenv("LUMA_AGENTS_API_KEY", "")
    luma_base_url: str = os.getenv("LUMA_BASE_URL", "https://agents.lumalabs.ai/v1").rstrip("/")
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "").strip()
    storyboard_model: str = os.getenv("UPAI_STORYBOARD_MODEL", "gpt-6.3-astra").strip()
    voicestudio_url: str = os.getenv("VOICESTUDIO_URL", "").rstrip("/")
    omnivoice_api_key: str = os.getenv("OMNIVOICE_API_KEY", "")
    voicestudio_translate_provider: str = os.getenv("VOICESTUDIO_TRANSLATE_PROVIDER", "").strip().lower()
    moderation_url: str = os.getenv("MODERATION_URL", "").rstrip("/")
    moderation_api_key: str = os.getenv("MODERATION_API_KEY", "")
    notification_webhook: str = os.getenv("UPAI_NOTIFICATION_WEBHOOK", "")
    ffmpeg_path: str = os.getenv("FFMPEG_PATH", "ffmpeg")
    ffprobe_path: str = os.getenv("FFPROBE_PATH", "ffprobe")


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
