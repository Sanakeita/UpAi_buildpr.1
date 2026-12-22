from __future__ import annotations

import re
from pathlib import Path

import httpx

from .config import settings
from .moderation import moderate_text
from .providers.base import ProviderError


_LANGUAGES = {"fr": "French", "en": "English", "ar": "Arabic"}


def _seconds(value, fallback: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return max(0.0, number) if number == number else fallback


def _clean(value: object) -> str:
    text = str(value or "")
    return " ".join("".join(ch for ch in text if ch.isprintable() or ch in "\n\t").split())


def _wrap(text: str, width: int = 42) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        if len(word) > width:
            if current:
                lines.append(current)
                current = ""
            while len(word) > width:
                lines.append(word[:width])
                word = word[width:]
        candidate = f"{current} {word}".strip()
        if len(candidate) > width and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines or [""]


def _group_segments(payload: dict) -> list[dict]:
    raw = payload.get("segments")
    if not isinstance(raw, list):
        raw = []
    candidates = []
    cursor = 0.0
    for item in raw[:8000]:
        if not isinstance(item, dict):
            continue
        text = _clean(item.get("text"))
        if not text:
            continue
        start = _seconds(item.get("start"), cursor)
        end = _seconds(item.get("end"), start + 1.0)
        if end <= start:
            end = start + 0.2
        candidates.append({"start": start, "end": end, "text": text})
        cursor = end
    if not candidates:
        transcript = _clean(payload.get("text"))
        if not transcript:
            raise ProviderError("VoiceStudio n’a pas renvoyé de transcription exploitable.", "failed")
        duration = max(1.0, _seconds(payload.get("duration_s"), 5.0))
        candidates = [{"start": 0.0, "end": duration, "text": transcript}]

    grouped: list[dict] = []
    current: dict | None = None
    for item in candidates:
        if current is None:
            current = dict(item)
            continue
        combined = f"{current['text']} {item['text']}"
        too_long = len(combined) > 84
        too_long_time = item["end"] - current["start"] > 5.5
        sentence_done = bool(re.search(r"[.!?؟…]$", current["text"]))
        if too_long or too_long_time or sentence_done:
            grouped.append(current)
            current = dict(item)
        else:
            current["text"] = combined
            current["end"] = max(current["end"], item["end"])
    if current:
        grouped.append(current)
    return grouped


def _srt_stamp(value: float) -> str:
    millis = max(0, int(round(value * 1000)))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    seconds, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _ass_stamp(value: float) -> str:
    centis = max(0, int(round(value * 100)))
    hours, centis = divmod(centis, 360_000)
    minutes, centis = divmod(centis, 6_000)
    seconds, centis = divmod(centis, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centis:02d}"


def serialize_subtitles(cues: list[dict], style: str) -> tuple[bytes, bytes]:
    srt_rows = []
    ass_rows = []
    for index, cue in enumerate(cues, 1):
        start = _seconds(cue.get("start"), 0.0)
        end = max(start + 0.15, _seconds(cue.get("end"), start + 1.0))
        text = _clean(cue.get("text"))
        lines = _wrap(text)
        wrapped = "\r\n".join(lines)
        srt_rows.append(f"{index}\r\n{_srt_stamp(start)} --> {_srt_stamp(end)}\r\n{wrapped}")
        ass_text = r"\N".join(
            line.replace("\\", r"\\\\").replace("{", r"\{").replace("}", r"\}")
            for line in lines
        )
        ass_rows.append(f"Dialogue: 0,{_ass_stamp(start)},{_ass_stamp(end)},UPAI,,0,0,0,,{ass_text}")
    srt = ("\r\n\r\n".join(srt_rows) + "\r\n").encode("utf-8")
    presets = {
        "clean": (38, "&H00FFFFFF", 2, 38),
        "bold": (42, "&H00FFFFFF", 3, 42),
        "film": (36, "&H00E6E6E6", 2, 46),
    }
    font_size, primary, outline, margin = presets[style]
    header = (
        "[Script Info]\r\nScriptType: v4.00+\r\nWrapStyle: 2\r\nScaledBorderAndShadow: yes\r\n"
        "\r\n[V4+ Styles]\r\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\r\n"
        f"Style: UPAI,Arial,{font_size},{primary},&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,{outline},0,2,36,36,{margin},1\r\n"
        "\r\n[Events]\r\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\r\n"
    )
    ass = (header + "\r\n".join(ass_rows) + "\r\n").encode("utf-8")
    return srt, ass


async def _post(path: str, *, data=None, files=None, json_body=None) -> dict:
    if not settings.voicestudio_url or not settings.omnivoice_api_key:
        raise ProviderError("Configure VOICESTUDIO_URL et OMNIVOICE_API_KEY pour les sous-titres.", "failed")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=15)) as client:
            response = await client.post(
                settings.voicestudio_url + path,
                headers={"Authorization": f"Bearer {settings.omnivoice_api_key}"},
                data=data,
                files=files,
                json=json_body,
            )
    except httpx.HTTPError as exc:
        raise ProviderError("La connexion VoiceStudio a été interrompue. Le résultat doit être vérifié avant toute nouvelle demande.", "unknown") from exc
    if response.status_code >= 400:
        outcome = "failed" if response.status_code < 500 else "unknown"
        detail = ""
        try:
            payload = response.json()
            detail = str(payload.get("detail") or payload.get("message") or payload.get("error") or "")[:240]
        except ValueError:
            pass
        suffix = f" {detail}" if detail else ""
        raise ProviderError(f"VoiceStudio a refusé le traitement ({response.status_code}).{suffix}", outcome)
    try:
        payload = response.json()
    except ValueError as exc:
        raise ProviderError("VoiceStudio a renvoyé une réponse illisible.", "unknown") from exc
    if not isinstance(payload, dict):
        raise ProviderError("VoiceStudio a renvoyé une réponse inattendue.", "unknown")
    return payload


async def transcribe_and_translate(path: str, file_name: str, mime_type: str, source_language: str | None, target_language: str | None, style: str, progress=None) -> list[tuple[str, str, bytes]]:
    try:
        audio_bytes = Path(path).read_bytes()
    except OSError as exc:
        raise ProviderError("Le média sélectionné n’est plus disponible.", "failed") from exc
    if progress:
        await progress(18)
    payload = await _post(
        "/transcribe",
        data={"mode": "accurate", **({"language": _LANGUAGES[source_language]} if source_language else {})},
        files={"audio": (Path(file_name).name, audio_bytes, mime_type)},
    )
    detected = source_language or str(payload.get("language") or "").split("-")[0].lower()
    detected = {"english": "en", "eng": "en", "french": "fr", "fra": "fr", "ara": "ar", "arabic": "ar"}.get(detected, detected)
    if detected not in _LANGUAGES:
        raise ProviderError("La langue de la piste n’a pas été identifiée. Choisissez-la dans le formulaire puis relancez.", "failed")
    cues = _group_segments(payload)
    transcript = " ".join(cue["text"] for cue in cues)
    await moderate_text(transcript)

    output_language = detected
    if progress:
        await progress(55)
    if target_language and target_language != detected:
        if progress:
            await progress(62)
        segments = [
            {"id": str(index), "text": cue["text"], "start": cue["start"], "end": cue["end"], "slot_seconds": max(0.2, cue["end"] - cue["start"])}
            for index, cue in enumerate(cues)
        ]
        body = {"segments": segments, "source_lang": detected, "target_lang": target_language, "quality": "fast"}
        if settings.voicestudio_translate_provider:
            body["provider"] = settings.voicestudio_translate_provider
        translated = await _post("/dub/translate", json_body=body)
        rows = translated.get("translated")
        if not isinstance(rows, list) or len(rows) != len(cues):
            raise ProviderError("VoiceStudio n’a pas traduit toutes les lignes de sous-titres.", "unknown")
        by_id = {str(row.get("id")): row for row in rows if isinstance(row, dict)}
        localized = []
        for index, cue in enumerate(cues):
            row = by_id.get(str(index))
            text = _clean(row.get("text")) if row else ""
            if not text or (row and row.get("error")):
                raise ProviderError("Une ligne n’a pas pu être traduite. Vérifiez le fournisseur de traduction VoiceStudio.", "failed")
            localized.append({**cue, "text": text})
        cues = localized
        output_language = target_language
        await moderate_text("\n".join(cue["text"] for cue in cues))
    if progress:
        await progress(82)

    srt, ass = serialize_subtitles(cues, style)
    suffix = f"-{output_language}"
    safe_base = re.sub(r"[^A-Za-z0-9._-]", "_", Path(file_name).stem)[:80] or "media"
    return [
        (f"{safe_base}{suffix}.srt", "application/x-subrip", srt),
        (f"{safe_base}{suffix}.ass", "text/x-ssa", ass),
    ]
