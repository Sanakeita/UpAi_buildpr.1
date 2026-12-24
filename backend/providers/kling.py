from __future__ import annotations

import httpx

from ..config import settings
from .base import ProviderError, RemoteStatus, RemoteTask, VideoProvider, require_http_url


class KlingProvider(VideoProvider):
    name = "kling"
    capabilities = {
        "modes": ["text-to-video", "image-to-video", "video-to-video", "video-edit", "keyframes", "references", "motion-control"],
        "durations": [5, 10, 15, 30],
        "assembled_durations": [60],
        "resolutions": ["720p", "1080p", "4k"],
        "mode_resolutions": {"motion-control": {"high": ["720p", "1080p"]}},
        "fps": [24],
        "mode_fps": {"motion-control": []},
        "ratios": ["16:9", "9:16", "1:1"],
        "mode_ratio_follows_input": ["image-to-video", "keyframes", "motion-control"],
        "mode_duration_follows_input": ["motion-control"],
        "mode_max_source_duration_seconds": {"motion-control": 30},
        "mode_model_quality": {"motion-control": ["high"]},
        "mode_variants": {"motion-control": [1]},
        "mode_parameter_support": {
            "motion-control": {
                "seed": False,
                "fps": False,
                "camera": True,
                "framing": True,
                "depth_of_field": False,
                "focal_length": False,
                "motion_strength": False,
                "prompt_adherence": False,
            }
        },
        "model_quality": ["high"],
        "variants": [1],
        "seed": True,
        "camera": True,
        "framing": True,
        "depth_of_field": False,
        "focal_length": True,
        "motion_strength": True,
        "movement_mask": False,
        "max_references": 15,
        "mode_max_references": {"video-to-video": {"high": 14}, "video-edit": {"high": 14}},
    }

    def __init__(self):
        if not settings.kling_api_key:
            raise ProviderError("KLING_API_KEY n’est pas configurée.", "failed")
        self.base = settings.kling_base_url
        self.headers = {"Authorization": f"Bearer {settings.kling_api_key}"}

    async def submit(self, request: dict) -> RemoteTask:
        has_motion_mask = bool(request.get("dynamic_mask_url") or request.get("static_mask_url") or request.get("motion_trajectory"))
        if has_motion_mask:
            if settings.kling_image_model != "kling-v1":
                raise ProviderError("Configure KLING_IMAGE_MODEL=kling-v1 pour utiliser le pinceau Kling.", "failed")
            if request["mode"] != "image-to-video" or request.get("duration") != 5 or not request.get("start_image_url"):
                raise ProviderError("Le pinceau Kling demande une image de départ et une vidéo de 5 secondes.", "failed")
            if request.get("end_image_url") or request.get("reference_urls"):
                raise ProviderError("Le pinceau Kling ne peut pas être combiné aux images de fin ou références.", "failed")
            if request.get("seed") is not None:
                raise ProviderError("Le pinceau Kling V1 ne prend pas en charge le seed.", "failed")
            width, height = request.get("motion_source_width"), request.get("motion_source_height")
            if not isinstance(width, int) or not isinstance(height, int) or width < 1 or height < 1:
                raise ProviderError("Les dimensions de l’image source sont invalides.", "failed")
            body = {
                "model_name": "kling-v1",
                "image": request["start_image_url"],
                "prompt": request["prompt"] + f"\nCamera: {request.get('camera', 'static')}; framing: {request.get('framing', 'wide')}; focal length: {request.get('focal_length', 50)} mm; motion strength: {request.get('motion_strength', 50)}%.",
                "negative_prompt": request.get("negative_prompt", ""),
                "duration": "5",
                "mode": "std" if request.get("resolution") == "720p" else "pro",
                "sound": "off",
            }
            if request.get("dynamic_mask_url"):
                trajectory = request.get("motion_trajectory") or []
                if not 2 <= len(trajectory) <= 77:
                    raise ProviderError("La trajectoire dynamique doit contenir entre 2 et 77 points.", "failed")
                body["dynamic_masks"] = [{
                    "mask": request["dynamic_mask_url"],
                    "trajectories": [
                        {"x": round(float(point["x"]) * (width - 1)), "y": round(float(point["y"]) * (height - 1))}
                        for point in trajectory
                    ],
                }]
            elif request.get("motion_trajectory"):
                raise ProviderError("Une trajectoire nécessite un masque dynamique.", "failed")
            if request.get("static_mask_url"):
                body["static_mask"] = request["static_mask_url"]
            if not body.get("dynamic_masks") and not body.get("static_mask"):
                raise ProviderError("Ajoutez un masque dynamique ou fixe.", "failed")
            try:
                async with httpx.AsyncClient(timeout=30) as client:
                    response = await client.post(f"{self.base}/v1/videos/image2video", headers=self.headers, json=body)
            except httpx.HTTPError as exc:
                raise ProviderError("Connexion Kling interrompue avant la confirmation de la tâche.", "unknown") from exc
            if response.status_code >= 400:
                outcome = "failed" if 400 <= response.status_code < 500 else "unknown"
                raise ProviderError(f"Kling a refusé la tâche ({response.status_code}).", outcome)
            data = response.json().get("data", {})
            task_id = data.get("task_id") or data.get("id")
            if not task_id:
                raise ProviderError("Kling n’a pas renvoyé d’identifiant de tâche.", "unknown")
            return RemoteTask(f"kling-v1:{task_id}")

        prompt = request["prompt"]
        if request["mode"] in {"video-to-video", "video-edit"} and request.get("source_video_url"):
            prompt = "Edit @source_video. " + prompt
        if request.get("negative_prompt"):
            prompt += "\nAvoid: " + request["negative_prompt"]
        if request["mode"] == "motion-control":
            prompt += f"\nCamera: {request['camera']}; framing: {request['framing']}."
            if len(prompt) > 2500:
                raise ProviderError("Le prompt final Kling Motion Control dépasse 2 500 caractères.", "failed")
            if not request.get("start_image_url") or not request.get("source_video_url"):
                raise ProviderError("Une image de personnage et une vidéo de mouvement sont requises.", "failed")
            orientation = request.get("character_orientation", "video")
            max_duration = 10 if orientation == "image" else 30
            duration = request.get("source_duration_seconds")
            if orientation not in {"image", "video"} or duration is None or not 3 <= float(duration) <= max_duration:
                raise ProviderError(f"La vidéo de mouvement doit durer entre 3 et {max_duration} secondes pour cette orientation.", "failed")
            endpoint = "motion-control/kling-3.0"
            body = {
                "contents": [
                    {"type": "prompt", "text": prompt},
                    {"type": "image", "url": request["start_image_url"]},
                    {"type": "video", "url": request["source_video_url"]},
                ],
                "settings": {
                    "character_orientation": orientation,
                    "resolution": request["resolution"],
                    "audio": "off",
                },
            }
        else:
            prompt += f"\nCamera: {request['camera']}; framing: {request['framing']}; focal length: {request['focal_length']} mm; motion strength: {request['motion_strength']}%."
        settings_body = {"duration": request["duration"], "resolution": request["resolution"], "aspect_ratio": request["aspect_ratio"]}
        if request.get("seed") is not None:
            settings_body["seed"] = request["seed"]
        if request["mode"] == "text-to-video":
            endpoint = "text-to-video/kling-4.0"
            settings_body["aspect_ratio"] = request["aspect_ratio"]
            body = {"prompt": prompt, "settings": settings_body}
        elif request["mode"] in {"image-to-video", "keyframes"}:
            endpoint = "image-to-video/kling-4.0"
            contents = [{"type": "prompt", "text": prompt}]
            if request.get("start_image_url"):
                contents.append({"type": "first_frame", "url": request["start_image_url"], "id": "first_frame"})
            if request.get("end_image_url"):
                contents.append({"type": "last_frame", "url": request["end_image_url"], "id": "last_frame"})
            body = {"contents": contents, "settings": {"duration": request["duration"], "resolution": request["resolution"]}}
        elif request["mode"] != "motion-control":
            endpoint = "omni-video/kling-4.0"
            contents = [{"type": "prompt", "text": prompt}]
            if request.get("start_image_url"):
                contents.append({"type": "first_frame", "url": request["start_image_url"], "id": "first_frame"})
            if request.get("end_image_url"):
                contents.append({"type": "last_frame", "url": request["end_image_url"], "id": "last_frame"})
            if request.get("source_video_url"):
                contents.append({"type": "base_video", "url": request["source_video_url"], "id": "source_video"})
            for index, url in enumerate(request.get("reference_urls", [])):
                contents.append({"type": "refer_image", "url": url, "id": f"reference_{index + 1}"})
            body = {"contents": contents, "settings": settings_body}
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(f"{self.base}/{endpoint}", headers=self.headers, json=body)
        except httpx.HTTPError as exc:
            raise ProviderError("Connexion Kling interrompue avant la confirmation de la tâche.", "unknown") from exc
        if response.status_code >= 400:
            outcome = "failed" if 400 <= response.status_code < 500 else "unknown"
            raise ProviderError(f"Kling a refusé la tâche ({response.status_code}).", outcome)
        data = response.json().get("data", {})
        task_id = data.get("task_id") or data.get("id")
        if not task_id:
            raise ProviderError("Kling n’a pas renvoyé d’identifiant de tâche.", "unknown")
        return RemoteTask(str(task_id))

    async def poll(self, remote_id: str) -> RemoteStatus:
        is_legacy = remote_id.startswith("kling-v1:")
        if is_legacy:
            task_id = remote_id.removeprefix("kling-v1:")
            url = f"{self.base}/v1/videos/image2video/{task_id}"
            params = None
        else:
            url = f"{self.base}/tasks"
            params = {"task_ids": remote_id}
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.get(url, params=params, headers=self.headers)
        except httpx.HTTPError as exc:
            raise ProviderError("L’état de la tâche Kling n’a pas pu être vérifié.", "unknown") from exc
        if response.status_code >= 500:
            raise ProviderError("Le suivi de la tâche Kling est indisponible.", "unknown")
        if response.status_code >= 400:
            raise ProviderError("Kling ne reconnaît plus cette tâche.", "unknown")
        data = response.json().get("data", [])
        payload = data[0] if isinstance(data, list) and data else data if isinstance(data, dict) else {}
        state = str(payload.get("task_status") or payload.get("status") or "processing").lower()
        status = "completed" if state in {"succeed", "succeeded", "completed", "success"} else "failed" if state in {"failed", "error"} else "running"
        outputs = payload.get("outputs", [])
        video = next((item for item in outputs if isinstance(item, dict) and item.get("type") == "video"), {}) if isinstance(outputs, list) else {}
        task_result = payload.get("task_result") or {}
        videos = task_result.get("videos") or []
        urls = [item.get("url") for item in videos if isinstance(item, dict) and isinstance(item.get("url"), str)]
        url = video.get("url") or (urls[0] if urls else None) or payload.get("video_url")
        return RemoteStatus(status, 100 if status == "completed" else 55, url, payload.get("task_status_msg") or payload.get("message"), urls or None)

    async def download(self, url: str) -> tuple[bytes, str]:
        require_http_url(url)
        try:
            async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
                response = await client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ProviderError("Le résultat Kling n’a pas pu être téléchargé.", "unknown") from exc
        return response.content, response.headers.get("content-type", "video/mp4")
