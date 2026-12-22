from __future__ import annotations

import httpx

from ..config import settings
from .base import ProviderError, RemoteStatus, RemoteTask, VideoProvider, require_http_url


_MODELS = {"fast": "seedance2_5_flash", "economy": "seedance2_5", "high": "seedance2_6"}
_RATIOS = {
    "seedance2_5_flash": {
        "720p": {"16:9": "1280:720", "9:16": "720:1280", "1:1": "960:960"},
    },
    "seedance2_5": {
        "720p": {"16:9": "1280:720", "9:16": "720:1280", "1:1": "960:960"},
        "1080p": {"16:9": "1920:1080", "9:16": "1080:1920", "1:1": "1440:1440"},
        "4k": {"16:9": "3840:2160", "9:16": "2160:3840", "1:1": "3840:3840"},
    },
    "seedance2_6": {
        "720p": {"16:9": "1280:720", "9:16": "720:1280", "1:1": "960:960"},
        "1080p": {"16:9": "1920:1080", "9:16": "1080:1920", "1:1": "1440:1440"},
        "4k": {"16:9": "3840:2160", "9:16": "2160:3840", "1:1": "3840:3840"},
    },
}


class RunwayProvider(VideoProvider):
    name = "runway"
    capabilities = {
        "modes": ["text-to-video", "image-to-video", "video-to-video", "video-edit", "keyframes", "references", "extend", "lipsync", "avatar"],
        "durations": [5, 10, 15, 30],
        "assembled_durations": [60],
        "resolutions": ["720p", "1080p", "4k"],
        "ratios": ["16:9", "9:16", "1:1"],
        "model_quality": ["fast", "economy", "high"],
        "mode_model_quality": {
            "video-to-video": ["fast", "economy", "high"],
            "video-edit": ["fast", "economy", "high"],
            "extend": ["fast", "economy", "high"],
            "lipsync": ["high"],
            "avatar": ["high"],
        },
        "mode_resolutions": {
            "text-to-video": {"fast": ["720p"], "economy": ["720p", "1080p", "4k"], "high": ["720p", "1080p", "4k"]},
            "image-to-video": {"fast": ["720p"], "economy": ["720p", "1080p", "4k"], "high": ["720p", "1080p", "4k"]},
            "keyframes": {"fast": ["720p"], "economy": ["720p", "1080p", "4k"], "high": ["720p", "1080p", "4k"]},
            "references": {"fast": ["720p"], "economy": ["720p", "1080p", "4k"], "high": ["720p", "1080p", "4k"]},
            "video-to-video": {"fast": ["720p"], "economy": ["720p", "1080p", "4k"], "high": ["720p", "1080p", "4k"]},
            "video-edit": {"fast": ["720p"], "economy": ["720p", "1080p"], "high": ["720p", "1080p", "4k"]},
            "extend": {"fast": ["720p"], "economy": ["720p", "1080p"], "high": ["720p", "1080p", "4k"]},
            "lipsync": {"high": ["720p"]},
        },
        "mode_ratios": {"video-edit": [], "extend": [], "lipsync": ["16:9", "9:16", "1:1"]},
        "mode_ratio_follows_input": ["image-to-video", "keyframes", "video-edit", "extend"],
        "mode_resolution_follows_input": ["image-to-video", "keyframes", "video-edit", "extend"],
        "mode_variants": {"video-to-video": [1], "video-edit": [1], "extend": [1], "lipsync": [1], "avatar": [1]},
        "mode_parameter_support": {
            "lipsync": {"camera": False, "framing": False, "depth_of_field": False, "focal_length": False, "motion_strength": True, "prompt_adherence": False},
            "avatar": {"seed": False, "camera": False, "framing": False, "depth_of_field": False, "focal_length": False, "motion_strength": False, "prompt_adherence": False},
        },
        "mode_min_images": {"keyframes": 1},
        "fps": [24],
        "variants": [1],
        "seed": True,
        "camera": True,
        "framing": True,
        "depth_of_field": True,
        "focal_length": True,
        "motion_strength": True,
        "prompt_adherence": False,
        "movement_mask": False,
        "max_references": 30,
        "mode_max_references": {"references": {"fast": 10, "economy": 30, "high": 30}, "video-to-video": {"fast": 10, "economy": 30, "high": 30}, "video-edit": {"fast": 10, "economy": 30, "high": 30}, "extend": {"fast": 0, "economy": 0, "high": 0}},
    }

    def __init__(self):
        if not settings.runway_api_key:
            raise ProviderError("RUNWAY_API_KEY n’est pas configurée.", "failed")
        self.base = settings.runway_base_url
        self.headers = {"Authorization": f"Bearer {settings.runway_api_key}", "X-Runway-Version": settings.runway_version}

    @staticmethod
    def _ratio(model: str, resolution: str, ratio: str) -> str:
        try:
            return _RATIOS[model][resolution][ratio]
        except KeyError as exc:
            raise ProviderError("Ce format ou cette résolution n’est pas pris en charge par le modèle Runway choisi.", "failed") from exc

    @staticmethod
    def _prompt(request: dict) -> str:
        prompt = request.get("prompt", "").strip()
        if request.get("negative_prompt", "").strip():
            prompt += "\nAvoid: " + request["negative_prompt"].strip()
        prompt += f"\nCamera: {request['camera']}; framing: {request['framing']}; depth of field: {request.get('depth_of_field', 0.5)}; focal length: {request['focal_length']} mm; motion strength: {request['motion_strength']}%."
        return prompt

    async def _post_task(self, endpoint: str, body: dict, label: str) -> RemoteTask:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(f"{self.base}/{endpoint}", headers=self.headers, json=body)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Connexion Runway interrompue avant la confirmation de {label}.", "unknown") from exc
        if response.status_code >= 400:
            outcome = "failed" if 400 <= response.status_code < 500 else "unknown"
            raise ProviderError(f"Runway a refusé {label} ({response.status_code}).", outcome)
        try:
            task_id = response.json().get("id")
        except (ValueError, AttributeError) as exc:
            raise ProviderError(f"Runway a renvoyé une réponse illisible pour {label}.", "unknown") from exc
        if not isinstance(task_id, str) or not task_id:
            raise ProviderError(f"Runway n’a pas renvoyé d’identifiant de tâche pour {label}.", "unknown")
        return RemoteTask(task_id)

    async def submit(self, request: dict) -> RemoteTask:
        mode = request["mode"]
        if mode == "avatar":
            return await self.submit_avatar_video(request)
        if mode == "lipsync":
            from ..lipsync import runway_act_two_payload

            return await self._post_task("character_performance", runway_act_two_payload(request), "la synchronisation labiale")

        model = _MODELS.get(request.get("model_quality", "high"))
        if not model:
            raise ProviderError("Le modèle Runway demandé n’est pas disponible.", "failed")
        prompt = self._prompt(request)
        body: dict = {"model": model, "promptText": prompt, "duration": request["duration"]}
        if request.get("seed") is not None:
            body["seed"] = request["seed"]
        refs = [{"uri": url} for url in request.get("reference_urls", [])]
        ratio = None if mode in {"image-to-video", "keyframes", "video-edit", "extend"} else self._ratio(model, request["resolution"], request["aspect_ratio"])

        if mode in {"video-to-video", "video-edit", "extend"}:
            source = request.get("source_video_url")
            if not source:
                raise ProviderError("Une vidéo source est requise pour ce mode.", "failed")
            body["promptVideo"] = source
            body["mode"] = {"video-to-video": "reference", "video-edit": "edit", "extend": "extend"}[mode]
            if mode == "video-edit":
                body["duration"] = "auto"
            if mode == "video-to-video":
                body["ratio"] = ratio
            if refs and mode != "extend":
                body["references"] = refs
            return await self._post_task("video_to_video", body, "la génération vidéo")

        if mode == "image-to-video":
            start = request.get("start_image_url")
            if not start:
                raise ProviderError("Une image de départ est requise pour ce mode.", "failed")
            body["promptImage"] = start
            endpoint = "image_to_video"
        elif mode == "keyframes":
            frames = []
            if request.get("start_image_url"):
                frames.append({"uri": request["start_image_url"], "position": "first"})
            if request.get("end_image_url"):
                frames.append({"uri": request["end_image_url"], "position": "last"})
            if not frames:
                raise ProviderError("Ajoutez une première ou une dernière image.", "failed")
            body["promptImage"] = frames
            endpoint = "image_to_video"
        elif mode in {"text-to-video", "references"}:
            endpoint = "text_to_video"
            body["ratio"] = ratio
        else:
            raise ProviderError("Ce mode n’est pas pris en charge par Runway.", "failed")

        if refs:
            body["references"] = refs
        return await self._post_task(endpoint, body, "la génération vidéo")

    async def submit_avatar_video(self, request: dict) -> RemoteTask:
        voice = (
            {"type": "custom", "id": request["voice_id"]}
            if request.get("voice_id")
            else {"type": "preset", "presetId": request["voice_preset"]}
        )
        body = {
            "model": "gwm1_avatars",
            "avatar": {"type": "runway-preset", "presetId": request["avatar_preset"]},
            "speech": {"type": "text", "text": request["script"], "voice": voice},
        }
        return await self._post_task("avatar_videos", body, "la vidéo avatar")

    async def poll(self, remote_id: str) -> RemoteStatus:
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.get(f"{self.base}/tasks/{remote_id}", headers=self.headers)
        except httpx.HTTPError as exc:
            raise ProviderError("L’état de la tâche Runway n’a pas pu être vérifié.", "unknown") from exc
        if response.status_code >= 400:
            raise ProviderError("Runway n’a pas renvoyé l’état de la tâche.", "unknown")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError("Runway a renvoyé un état illisible pour la tâche.", "unknown") from exc
        state = str(payload.get("status", "PENDING")).upper()
        status = "completed" if state in {"SUCCEEDED", "COMPLETED"} else "failed" if state in {"FAILED", "CANCELED", "CANCELLED"} else "running"
        output = payload.get("output") or []
        urls = [item for item in output if isinstance(item, str) and item.startswith("https://")] if isinstance(output, list) else []
        url = urls[0] if urls else payload.get("video_url")
        return RemoteStatus(status, 100 if status == "completed" else 50, url, payload.get("failure") or payload.get("error"), result_urls=urls)

    async def download(self, url: str) -> tuple[bytes, str]:
        require_http_url(url)
        try:
            async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
                response = await client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError("Le résultat Runway n’a pas pu être téléchargé.", "unknown") from exc
        return response.content, response.headers.get("content-type", "video/mp4")
