from __future__ import annotations

import httpx

from ..config import settings
from .base import ProviderError, RemoteStatus, RemoteTask, VideoProvider, require_http_url


class LumaProvider(VideoProvider):
    name = "luma"
    capabilities = {
        "modes": ["text-to-video", "image-to-video", "video-to-video", "video-edit", "keyframes", "references", "extend"],
        "durations": [5, 10],
        "assembled_durations": [15, 30, 60],
        "mode_durations": {
            "text-to-video": [5, 10],
            "image-to-video": [5],
            "video-to-video": [],
            "video-edit": [],
            "keyframes": [5],
            "references": [5, 10],
            "extend": [5, 10],
        },
        "resolutions": ["720p", "1080p"],
        "mode_resolutions": {
            "text-to-video": {"high": ["720p", "1080p"]},
            "image-to-video": {"high": ["720p", "1080p"]},
            "keyframes": {"high": ["720p", "1080p"]},
            "references": {"high": ["720p", "1080p"]},
            "video-to-video": {"high": ["720p", "1080p"]},
            "video-edit": {"high": ["720p", "1080p"]},
            "extend": {"high": ["720p", "1080p"]},
        },
        "fps": [24],
        "ratios": ["16:9", "9:16", "1:1"],
        "mode_ratio_follows_input": ["video-to-video", "video-edit", "extend"],
        "mode_resolution_follows_input": ["video-to-video", "video-edit", "extend"],
        "mode_duration_follows_input": ["video-to-video", "video-edit"],
        "model_quality": ["high"],
        "variants": [1],
        "seed": False,
        "camera": False,
        "framing": False,
        "depth_of_field": False,
        "focal_length": False,
        "motion_strength": False,
        "prompt_adherence": False,
        "movement_mask": False,
        "max_references": 15,
        "mode_min_images": {"image-to-video": 1, "keyframes": 1, "references": 1},
        "mode_max_source_duration_seconds": {"video-to-video": 18, "video-edit": 18},
        "note": "Luma Ray 3.2 : vidéo, retouche, prolongation et images d’ancrage.",
    }

    def __init__(self):
        if not settings.luma_api_key:
            raise ProviderError("LUMA_AGENTS_API_KEY n’est pas configurée.", "failed")
        self.base = settings.luma_base_url
        self.headers = {"Authorization": f"Bearer {settings.luma_api_key}"}

    @staticmethod
    def build_request(request: dict) -> dict:
        mode = request.get("mode")
        if mode not in LumaProvider.capabilities["modes"]:
            raise ProviderError("Luma ne prend pas en charge ce mode.", "failed")
        prompt = str(request.get("prompt", "")).strip()
        negative = str(request.get("negative_prompt", "")).strip()
        if negative:
            prompt += "\nAvoid: " + negative
        duration = int(request.get("duration", 5))
        resolution = str(request.get("resolution", "720p"))
        body: dict = {"model": "ray-3.2", "type": "video", "prompt": prompt}
        video: dict = {"resolution": resolution, "duration": f"{duration}s"}

        if mode in {"video-to-video", "video-edit"}:
            source_url = request.get("source_video_url")
            source_type = request.get("source_video_mime_type", "video/mp4")
            if not source_url:
                raise ProviderError("Une vidéo source est requise pour modifier le clip.", "failed")
            require_http_url(source_url)
            if not str(source_type).startswith("video/"):
                raise ProviderError("Le média source doit être une vidéo.", "failed")
            body["type"] = "video_edit"
            body["source"] = {"url": source_url, "media_type": source_type}
            video.pop("duration", None)
            video["edit"] = {"auto_controls": True}
        elif mode == "extend":
            generation_id = request.get("source_generation_id")
            if not generation_id:
                raise ProviderError("La prolongation Luma exige un clip déjà généré par Luma.", "failed")
            video["start_frame"] = {"generation_id": generation_id}
        elif mode == "image-to-video":
            start = request.get("start_image_url")
            if not start:
                raise ProviderError("Une image de départ est requise pour ce mode.", "failed")
            require_http_url(start)
            video["start_frame"] = {"url": start}
            if duration != 5:
                raise ProviderError("Luma accepte une image de départ avec une durée de 5 secondes.", "failed")
        elif mode == "keyframes":
            start = request.get("start_image_url")
            end = request.get("end_image_url")
            if not start and not end:
                raise ProviderError("Ajoutez une première ou une dernière image.", "failed")
            if start:
                require_http_url(start)
                video["start_frame"] = {"url": start}
            if end:
                require_http_url(end)
                video["end_frame"] = {"url": end}
            if duration != 5:
                raise ProviderError("Luma accepte les images de début et de fin avec une durée de 5 secondes.", "failed")
        elif mode == "references":
            urls = request.get("reference_urls") or []
            if not 1 <= len(urls) <= LumaProvider.capabilities["max_references"]:
                raise ProviderError("Luma accepte de 1 à 15 images d’ancrage.", "failed")
            for url in urls:
                require_http_url(url)
            frames = duration * 24
            video["keyframes"] = [{"url": url} for url in urls]
            video["keyframe_indexes"] = [round(i * frames / (len(urls) - 1)) for i in range(len(urls))] if len(urls) > 1 else [0]
        elif mode != "text-to-video":
            raise ProviderError("Luma ne prend pas en charge ce mode.", "failed")

        if mode not in {"video-to-video", "video-edit", "extend"}:
            body["aspect_ratio"] = request.get("aspect_ratio", "16:9")
        body["video"] = video
        return body

    async def submit(self, request: dict) -> RemoteTask:
        body = self.build_request(request)
        try:
            async with httpx.AsyncClient(timeout=45) as client:
                response = await client.post(f"{self.base}/generations", headers=self.headers, json=body)
        except httpx.HTTPError as exc:
            raise ProviderError("Connexion Luma interrompue avant la confirmation de la tâche.", "unknown") from exc
        if response.status_code >= 400:
            outcome = "failed" if 400 <= response.status_code < 500 else "unknown"
            raise ProviderError(f"Luma a refusé la tâche ({response.status_code}).", outcome)
        try:
            generation_id = response.json().get("id")
        except (ValueError, AttributeError) as exc:
            raise ProviderError("Luma a renvoyé une réponse illisible après l’envoi.", "unknown") from exc
        if not isinstance(generation_id, str) or not generation_id:
            raise ProviderError("Luma n’a pas renvoyé d’identifiant de tâche.", "unknown")
        return RemoteTask(generation_id)

    async def poll(self, remote_id: str) -> RemoteStatus:
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.get(f"{self.base}/generations/{remote_id}", headers=self.headers)
        except httpx.HTTPError as exc:
            raise ProviderError("L’état de la tâche Luma n’a pas pu être vérifié.", "unknown") from exc
        if response.status_code >= 400:
            raise ProviderError("Luma n’a pas renvoyé l’état de la tâche.", "unknown")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError("Luma a renvoyé un état illisible pour la tâche.", "unknown") from exc
        state = str(payload.get("state", "queued")).lower()
        if state == "failed":
            return RemoteStatus("failed", 100, message=payload.get("failure_reason") or "Luma a échoué.")
        if state != "completed":
            return RemoteStatus("running", 50)
        output = payload.get("output") or []
        urls = [item["url"] for item in output if isinstance(item, dict) and item.get("type") == "video" and isinstance(item.get("url"), str)] if isinstance(output, list) else []
        if not urls:
            raise ProviderError("Luma a terminé sans adresse de vidéo exploitable.", "unknown")
        return RemoteStatus("completed", 100, urls[0], result_urls=urls)

    async def download(self, url: str) -> tuple[bytes, str]:
        require_http_url(url)
        try:
            async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
                response = await client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError("Le résultat Luma n’a pas pu être téléchargé.", "unknown") from exc
        return response.content, response.headers.get("content-type", "video/mp4")
