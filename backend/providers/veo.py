from __future__ import annotations

import asyncio
import base64
from urllib.parse import urlparse

import httpx

from ..config import settings
from ..ffmpeg_assembly import prepare_veo_image, prepare_veo_mask, prepare_veo_video
from .base import ProviderError, RemoteStatus, RemoteTask, VideoProvider, require_http_url


_MODELS = {
    "fast": "veo-3.1-fast-generate-001",
    "high": "veo-3.1-generate-001",
}
_MASK_EDIT_MODEL = "veo-2.0-generate-preview"
_ALLOWED_OPERATION_MODELS = {*_MODELS.values(), _MASK_EDIT_MODEL, "veo-2.0-generate-001"}
_IMAGE_MODES = {"image-to-video", "keyframes", "references"}


class VeoProvider(VideoProvider):
    name = "veo"
    capabilities = {
        "modes": ["text-to-video", "image-to-video", "keyframes", "references", "video-edit"],
        "durations": [5],
        "assembled_durations": [10, 15, 30, 60],
        "resolutions": ["720p", "1080p", "4k"],
        "mode_resolutions": {
            **{
                mode: {
                    "fast": ["720p", "1080p"],
                    "high": ["720p", "1080p", "4k"],
                }
                for mode in ("text-to-video", "image-to-video", "keyframes", "references")
            },
            "video-edit": {"high": ["720p"]},
        },
        "fps": [24],
        "ratios": ["16:9", "9:16"],
        "model_quality": ["fast", "high"],
        "mode_model_quality": {
            **{
                mode: ["fast", "high"]
                for mode in ("text-to-video", "image-to-video", "keyframes", "references")
            },
            "video-edit": ["high"],
        },
        "mode_variants": {
            **{
                mode: [1, 2, 3, 4]
                for mode in ("text-to-video", "image-to-video", "keyframes", "references")
            },
            "video-edit": [1, 2, 3, 4],
        },
        "variants": [1, 2, 3, 4],
        "seed": True,
        "camera": False,
        "framing": False,
        "depth_of_field": False,
        "focal_length": False,
        "motion_strength": False,
        "movement_mask": False,
        "max_references": 3,
        "mode_min_images": {"keyframes": 2},
        "mode_requires_mask": {"video-edit": True},
        "mode_ratios": {"video-edit": []},
        "note": "Veo 3.1 gère la génération; l’édition par masque utilise Veo 2 en aperçu.",
    }

    async def _token(self) -> str:
        try:
            import google.auth
            from google.auth.transport.requests import Request

            def get_token():
                credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
                credentials.refresh(Request())
                return credentials.token

            return await asyncio.to_thread(get_token)
        except Exception as exc:
            raise ProviderError("Configure les identifiants Google Cloud pour Veo.", "failed") from exc

    def _endpoint(self, model: str, method: str) -> str:
        location = settings.google_location
        return (
            f"https://{location}-aiplatform.googleapis.com/v1/projects/"
            f"{settings.google_project_id}/locations/{location}/publishers/google/models/"
            f"{model}:{method}"
        )

    async def _image_input(self, client: httpx.AsyncClient, url: str) -> dict[str, str]:
        require_http_url(url)
        try:
            response = await client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError("Une image de référence n’a pas pu être lue depuis le stockage UPAI.", "failed") from exc
        content, mime = await prepare_veo_image(
            response.content,
            response.headers.get("content-type", "application/octet-stream"),
        )
        return {"mimeType": mime, "bytesBase64Encoded": base64.b64encode(content).decode("ascii")}

    async def _video_input(self, client: httpx.AsyncClient, url: str) -> dict[str, str]:
        require_http_url(url)
        try:
            response = await client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError("La vidéo source n’a pas pu être lue depuis le stockage UPAI.", "failed") from exc
        content, mime = await prepare_veo_video(
            response.content,
            response.headers.get("content-type", "application/octet-stream"),
        )
        return {"mimeType": mime, "bytesBase64Encoded": base64.b64encode(content).decode("ascii")}

    async def _mask_input(self, client: httpx.AsyncClient, url: str, mask_mode: str) -> dict[str, str]:
        require_http_url(url)
        try:
            response = await client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError("Le masque n’a pas pu être lu depuis le stockage UPAI.", "failed") from exc
        content, mime = await prepare_veo_mask(
            response.content,
            response.headers.get("content-type", "application/octet-stream"),
        )
        return {
            "mimeType": mime,
            "maskMode": mask_mode,
            "bytesBase64Encoded": base64.b64encode(content).decode("ascii"),
        }

    async def submit(self, request: dict) -> RemoteTask:
        if not settings.google_project_id or not settings.google_output_uri:
            raise ProviderError("Ajoute GOOGLE_CLOUD_PROJECT et GOOGLE_VIDEO_OUTPUT_URI pour Veo.", "failed")

        mode = request.get("mode")
        if mode not in self.capabilities["modes"]:
            raise ProviderError("Veo ne prend pas en charge ce mode de génération.", "failed")
        quality = request.get("model_quality", "high")
        model = _MASK_EDIT_MODEL if mode == "video-edit" else _MODELS.get(quality)
        if not model:
            raise ProviderError("Veo ne prend pas en charge ce niveau de qualité.", "failed")
        resolution = request.get("resolution", "720p")
        if resolution == "4k" and quality != "high":
            raise ProviderError("La résolution 4K demande le modèle Veo haute qualité.", "failed")

        instance: dict = {"prompt": request["prompt"]}
        parameters = {
            "storageUri": settings.google_output_uri,
            "sampleCount": request.get("variants", 1),
        }
        if mode != "video-edit":
            parameters.update({
                "aspectRatio": request.get("aspect_ratio", "16:9"),
                "durationSeconds": 8 if mode == "references" else 6,
                "resolution": resolution,
            })
        if request.get("negative_prompt"):
            parameters["negativePrompt"] = request["negative_prompt"]
        if request.get("seed") is not None:
            parameters["seed"] = request["seed"]

        token = await self._token()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10), follow_redirects=True) as client:
                if mode == "image-to-video":
                    start_url = request.get("start_image_url")
                    if not start_url:
                        raise ProviderError("Ajoute une image de départ pour ce mode.", "failed")
                    instance["image"] = await self._image_input(client, start_url)
                elif mode == "keyframes":
                    start_url = request.get("start_image_url")
                    end_url = request.get("end_image_url")
                    if not start_url or not end_url:
                        raise ProviderError("Veo demande une première et une dernière image.", "failed")
                    instance["image"] = await self._image_input(client, start_url)
                    instance["lastFrame"] = await self._image_input(client, end_url)
                elif mode == "references":
                    urls = request.get("reference_urls") or []
                    if not urls or len(urls) > self.capabilities["max_references"]:
                        raise ProviderError("Veo accepte de 1 à 3 images de référence.", "failed")
                    instance["referenceImages"] = [
                        {"image": await self._image_input(client, url), "referenceType": "asset"}
                        for url in urls
                    ]
                elif mode == "video-edit":
                    source_url = request.get("source_video_url")
                    mask_url = request.get("mask_url")
                    mask_mode = request.get("mask_mode")
                    if not source_url or not mask_url or mask_mode not in {"insert", "remove", "remove_static"}:
                        raise ProviderError("L’édition Veo demande une vidéo source et un masque compatible.", "failed")
                    instance["video"] = await self._video_input(client, source_url)
                    instance["mask"] = await self._mask_input(client, mask_url, mask_mode)

                response = await client.post(
                    self._endpoint(model, "predictLongRunning"),
                    headers={"Authorization": f"Bearer {token}"},
                    json={"instances": [instance], "parameters": parameters},
                )
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            raise ProviderError("Connexion Google Cloud interrompue avant la confirmation de la tâche.", "unknown") from exc

        if response.status_code >= 400:
            outcome = "failed" if 400 <= response.status_code < 500 else "unknown"
            raise ProviderError(f"Veo a refusé la tâche ({response.status_code}).", outcome)
        try:
            operation = response.json().get("name")
        except (ValueError, AttributeError) as exc:
            raise ProviderError("Veo a renvoyé une réponse illisible après l’envoi.", "unknown") from exc
        if not isinstance(operation, str) or not operation:
            raise ProviderError("Veo n’a pas renvoyé d’identifiant d’opération.", "unknown")
        return RemoteTask(f"{model}|{operation}")

    async def poll(self, remote_id: str) -> RemoteStatus:
        model, separator, operation = remote_id.partition("|")
        if not separator:
            model, operation = _MODELS["high"], remote_id
        operation_path = operation
        parsed_model = operation_path.split("/models/", 1)[1].split("/", 1)[0] if "/models/" in operation_path else model
        if parsed_model not in _ALLOWED_OPERATION_MODELS or not operation:
            raise ProviderError("L’identifiant d’opération Veo est illisible.", "unknown")
        token = await self._token()
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.post(
                    self._endpoint(parsed_model, "fetchPredictOperation"),
                    headers={"Authorization": f"Bearer {token}"},
                    json={"operationName": operation},
                )
        except httpx.HTTPError as exc:
            raise ProviderError("L’état de l’opération Veo n’a pas pu être vérifié.", "unknown") from exc
        if response.status_code >= 400:
            raise ProviderError("Google Cloud n’a pas renvoyé l’état de l’opération Veo.", "unknown")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError("Google Cloud a renvoyé un état illisible pour Veo.", "unknown") from exc
        if not payload.get("done"):
            return RemoteStatus("running", 50)
        if payload.get("error"):
            return RemoteStatus("failed", 100, message=str(payload["error"].get("message", "Échec Veo")))
        videos = payload.get("response", {}).get("videos", [])
        uris = [video.get("gcsUri") for video in videos if isinstance(video, dict)]
        uris = [uri for uri in uris if isinstance(uri, str) and uri.startswith("gs://")]
        if not uris:
            raise ProviderError("Veo a terminé sans chemin GCS exploitable.", "unknown")
        return RemoteStatus("completed", 100, uris[0], result_urls=uris)

    async def download(self, url: str) -> tuple[bytes, str]:
        if not url.startswith("gs://") or not settings.google_output_uri.startswith("gs://"):
            raise ProviderError("Veo a renvoyé un chemin de stockage invalide.", "unknown")
        configured = urlparse(settings.google_output_uri)
        result = urlparse(url)
        configured_prefix = configured.path.strip("/")
        result_key = result.path.strip("/")
        if (
            configured.netloc != result.netloc
            or not configured_prefix
            or not result_key.startswith(configured_prefix + "/")
        ):
            raise ProviderError("Le résultat Veo est hors du préfixe de stockage UPAI.", "unknown")
        try:
            from google.cloud import storage

            def read_object():
                client = storage.Client()
                return client.bucket(result.netloc).blob(result_key).download_as_bytes()

            content = await asyncio.to_thread(read_object)
        except Exception as exc:
            raise ProviderError("Le résultat Veo existe, mais le téléchargement GCS a échoué.", "unknown") from exc
        return content, "video/mp4"
