from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, model_validator


Mode = Literal["text-to-video", "image-to-video", "video-to-video", "video-edit", "keyframes", "references", "extend", "lipsync", "motion-control", "text-to-image"]
Provider = Literal["kling", "runway", "veo", "luma"]
VisualStyle = Literal["realistic", "cinematic", "animation", "3d", "drawing"]
ColorPalette = Literal["neutral", "warm", "cool", "monochrome", "high-contrast"]


class MotionTrajectoryPoint(BaseModel):
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)


class GenerationRequest(BaseModel):
    request_key: str = Field(min_length=8, max_length=80)
    mode: Mode
    provider: Provider
    prompt: str = Field(default="", max_length=12000)
    negative_prompt: str = Field(default="", max_length=4000)
    duration: int = Field(default=5, ge=5, le=60)
    aspect_ratio: Literal["16:9", "9:16", "1:1", "4:5"] = "16:9"
    resolution: Literal["720p", "1080p", "4k"] = "720p"
    fps: Literal[24, 30, 60] = 24
    seed: int | None = Field(default=None, ge=0, le=4_294_967_295)
    variants: int = Field(default=1, ge=1, le=4)
    prompt_adherence: int = Field(default=70, ge=0, le=100)
    model_quality: Literal["fast", "economy", "high"] = "high"
    visual_style: VisualStyle = "realistic"
    color_palette: ColorPalette = "neutral"
    camera: Literal["dolly", "pan", "zoom", "orbit", "handheld", "static"] = "static"
    framing: Literal["wide", "close", "overhead", "low"] = "wide"
    depth_of_field: float = Field(default=0.5, ge=0, le=1)
    focal_length: int = Field(default=50, ge=12, le=200)
    motion_strength: int = Field(default=50, ge=0, le=100)
    character_orientation: Literal["image", "video"] = "video"
    start_media_id: str | None = None
    end_media_id: str | None = None
    source_media_id: str | None = None
    character_media_id: str | None = None
    body_control: bool = False
    mask_media_id: str | None = None
    mask_mode: Literal["insert", "remove", "remove_static"] | None = None
    dynamic_mask_media_id: str | None = None
    static_mask_media_id: str | None = None
    motion_trajectory: list[MotionTrajectoryPoint] = Field(default_factory=list, max_length=77)
    motion_source_width: int | None = Field(default=None, ge=1, le=12000)
    motion_source_height: int | None = Field(default=None, ge=1, le=12000)
    reference_media_ids: list[str] = Field(default_factory=list, max_length=15)
    project_id: str | None = None

    @model_validator(mode="after")
    def validate_mode_inputs(self):
        if self.mode != "lipsync" and not self.prompt.strip():
            raise ValueError("Un prompt est requis pour ce mode.")
        if self.mode == "lipsync":
            if self.provider != "runway":
                raise ValueError("La synchronisation labiale est disponible avec Runway.")
            if not self.source_media_id or not self.character_media_id:
                raise ValueError("Choisissez une vidéo de performance et un média de personnage.")
            if self.duration not in {5, 10, 15, 30}:
                raise ValueError("Choisissez une durée compatible avec la tâche Runway.")
        elif self.character_media_id or self.body_control:
            raise ValueError("Les paramètres de personnage sont réservés à la synchronisation labiale.")
        if self.mode == "motion-control":
            if self.provider != "kling":
                raise ValueError("Le contrôle du mouvement est disponible avec Kling.")
            if not self.start_media_id or not self.source_media_id:
                raise ValueError("Choisissez une image de personnage et une vidéo de mouvement.")
            if len(self.prompt.strip()) + len(self.negative_prompt.strip()) > 2200:
                raise ValueError("Le prompt et les exclusions Kling Motion Control sont limités ensemble à 2 200 caractères.")
        if self.mode == "image-to-video" and not self.start_media_id:
            raise ValueError("Une image de départ est requise.")
        if self.mode in {"video-to-video", "video-edit", "extend", "lipsync", "motion-control"} and not self.source_media_id:
            raise ValueError("Une vidéo source est requise.")
        if self.mode == "keyframes" and not (self.start_media_id or self.end_media_id):
            raise ValueError("Ajoutez une image de début ou de fin.")
        if self.provider == "veo" and self.mode == "keyframes" and not (self.start_media_id and self.end_media_id):
            raise ValueError("Veo demande une première et une dernière image.")
        if self.provider == "veo" and self.mode == "video-edit" and not self.mask_media_id:
            raise ValueError("L’édition Veo demande une image de masque.")
        if self.provider == "veo" and self.mode == "video-edit" and not self.mask_mode:
            raise ValueError("Choisissez le comportement du masque Veo.")
        if (self.mask_media_id or self.mask_mode) and not (self.provider == "veo" and self.mode == "video-edit"):
            raise ValueError("Le masque vidéo est uniquement pris en charge par l’édition Veo.")
        motion_mask = bool(self.dynamic_mask_media_id or self.static_mask_media_id or self.motion_trajectory)
        if motion_mask:
            if self.provider != "kling" or self.mode != "image-to-video":
                raise ValueError("Le pinceau de mouvement est réservé au mode image vers vidéo de Kling.")
            if self.duration != 5:
                raise ValueError("Le pinceau de mouvement Kling exige un clip de 5 secondes.")
            if self.resolution == "4k":
                raise ValueError("Le pinceau Kling V1 prend en charge les sorties 720p et 1080p.")
            if self.end_media_id or self.reference_media_ids:
                raise ValueError("Le pinceau Kling ne peut pas être combiné à une image de fin ou aux références.")
            if not (self.dynamic_mask_media_id or self.static_mask_media_id):
                raise ValueError("Ajoutez un masque dynamique ou fixe.")
            if self.dynamic_mask_media_id and len(self.motion_trajectory) < 2:
                raise ValueError("Tracez une trajectoire d’au moins deux points pour un masque dynamique.")
            if not self.dynamic_mask_media_id and self.motion_trajectory:
                raise ValueError("La trajectoire doit être associée à un masque dynamique.")
            if self.motion_source_width is None or self.motion_source_height is None:
                raise ValueError("Les dimensions de l’image de départ sont requises pour le masque.")
        elif self.motion_source_width is not None or self.motion_source_height is not None:
            raise ValueError("Les dimensions source sont réservées au pinceau de mouvement Kling.")
        if self.mode == "references" and not self.reference_media_ids:
            raise ValueError("Ajoutez au moins une référence.")
        return self


class AvatarVideoRequest(BaseModel):
    request_key: str = Field(min_length=8, max_length=80)
    project_id: str | None = None
    script: str = Field(min_length=1, max_length=4500)
    avatar_preset: Literal[
        "game-character", "music-superstar", "game-character-man", "cat-character",
        "influencer", "tennis-coach", "human-resource", "fashion-designer", "cooking-teacher",
    ] = "human-resource"
    voice_preset: Literal[
        "victoria", "vincent", "clara", "drew", "skye", "max", "morgan", "felix",
        "mia", "marcus", "summer", "ruby", "aurora", "jasper", "leo", "adrian",
        "nina", "emma", "blake", "david", "maya", "nathan", "sam", "georgia",
        "petra", "adam", "zach", "violet", "roman", "luna",
    ] | None = None
    voice_profile_id: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def validate_request(self):
        self.script = self.script.strip()
        if not self.script:
            raise ValueError("Ajoutez le texte que l’avatar doit lire.")
        if self.voice_preset is None and not self.voice_profile_id:
            raise ValueError("Choisissez une voix Runway ou un profil vocal Runway enregistré.")
        if self.voice_preset is not None and self.voice_profile_id:
            raise ValueError("Choisissez une seule voix pour l’avatar.")
        return self


class StoryboardRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    script: str = Field(min_length=30, max_length=12000)
    continuity: str = Field(default="", max_length=2000)
    language: Literal["fr", "en", "ar"] = "fr"
    max_shots: int = Field(default=6, ge=2, le=12)


class ProjectInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    document: dict = Field(default_factory=dict)
    version: int = Field(default=1, ge=1)


class UserSettings(BaseModel):
    language: Literal["fr", "en", "ar"] = "fr"
    autosave: bool = True
    default_provider: Provider = "kling"
    default_ratio: Literal["16:9", "9:16", "1:1", "4:5"] = "16:9"
    default_resolution: Literal["720p", "1080p", "4k"] = "720p"
    default_fps: Literal[24, 30, 60] = 24
    subtitle_language: Literal["fr", "en", "ar"] = "fr"
    subtitle_style: Literal["clean", "bold", "film"] = "clean"
    default_voice_language: Literal["fr", "en", "ar"] = "fr"
    default_tone: str = Field(default="natural", max_length=80)
    export_bitrate: Literal["8M", "16M", "32M"] = "16M"
    watermark_enabled: bool = False


class AssemblyClip(BaseModel):
    media_id: str = Field(min_length=20, max_length=80)
    track: Literal["video", "voice", "music", "sfx"]
    start: float = Field(ge=0, le=600)
    duration: float = Field(gt=0, le=120)
    offset: float = Field(default=0, ge=0, le=600)
    volume: float = Field(default=1, ge=0, le=2)
    transition: Literal["cut", "fade"] = "cut"


class AssemblyRequest(BaseModel):
    project_id: str | None = None
    clips: list[AssemblyClip] = Field(min_length=1, max_length=64)
    format: Literal["mp4", "webm", "gif"] = "mp4"
    bitrate: Literal["8M", "16M", "32M"] = "16M"
    fps: Literal[24, 30, 60] = 24
    width: Literal[1280, 1920, 3840] = 1920
    height: Literal[720, 1080, 2160] = 1080


class AudioRequest(BaseModel):
    request_key: str = Field(min_length=8, max_length=80)
    project_id: str | None = None
    kind: Literal["voice", "clone", "music", "sfx"]
    text: str = Field(min_length=1, max_length=12000)
    language: Literal["fr", "en", "ar"] = "fr"
    tone: str = Field(default="natural", max_length=80)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    duration: int = Field(default=10, ge=1, le=120)
    reference_media_id: str | None = None
    reference_text: str = Field(default="", max_length=12000)
    consent_confirmed: bool = False
    voice_id: str | None = Field(default=None, max_length=80)
    voice_provider: Literal["runway", "voicestudio"] | None = None

    @model_validator(mode="after")
    def check_clone_consent(self):
        if self.kind == "clone" and (not self.reference_media_id or not self.consent_confirmed or not self.reference_text.strip()):
            raise ValueError("Le clonage exige un échantillon, son texte et la confirmation du droit d’utiliser cette voix.")
        if self.kind != "clone" and self.reference_media_id:
            raise ValueError("Un échantillon vocal n’est accepté que pour une demande de clonage.")
        if self.kind != "voice" and self.voice_id:
            raise ValueError("Un profil UPAI ne peut être sélectionné que pour une voix off.")
        if self.voice_id is None and self.voice_provider is not None:
            raise ValueError("Un fournisseur de profil vocal exige une voix sélectionnée.")
        return self


class SubtitleRequest(BaseModel):
    request_key: str = Field(min_length=8, max_length=80)
    project_id: str | None = None
    media_id: str = Field(min_length=20, max_length=80)
    source_language: Literal["fr", "en", "ar"] | None = None
    target_language: Literal["fr", "en", "ar"] | None = None
    style: Literal["clean", "bold", "film"] = "clean"


class MediaEditRequest(BaseModel):
    request_key: str = Field(min_length=8, max_length=80)
    project_id: str | None = None
    media_id: str = Field(min_length=20, max_length=80)
    operation: Literal["stabilize", "upscale", "interpolate"]
    resolution: Literal["1080p", "4k"] = "1080p"
    fps: Literal[30, 60] = 30


class VoiceProfileRequest(BaseModel):
    request_key: str = Field(min_length=8, max_length=80)
    name: str = Field(min_length=1, max_length=100)
    source: Literal["design", "clone"]
    prompt: str = Field(default="", min_length=0, max_length=1000)
    reference_media_id: str | None = None
    reference_text: str = Field(default="", max_length=12000)
    consent_confirmed: bool = False

    @model_validator(mode="after")
    def validate_source(self):
        if not self.name.strip():
            raise ValueError("Donnez un nom à cette voix.")
        if self.source == "design" and len(self.prompt.strip()) < 20:
            raise ValueError("La description de voix doit contenir au moins 20 caractères.")
        if self.source == "clone" and (not self.reference_media_id or not self.consent_confirmed):
            raise ValueError("Le clonage exige un échantillon et la confirmation du droit d’utiliser cette voix.")
        if self.source == "design" and self.reference_media_id:
            raise ValueError("Une voix conçue par description ne prend pas d’échantillon audio.")
        return self


class AdminRoleUpdate(BaseModel):
    is_admin: bool


class AdminCreditAdjustment(BaseModel):
    delta: int = Field(ge=-100000, le=100000)

    @model_validator(mode="after")
    def reject_zero(self):
        if self.delta == 0:
            raise ValueError("L’ajustement doit être différent de zéro.")
        return self
