from __future__ import annotations

import json
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from .storage import closing, connect, new_id, transaction


class AssetIndexRequest(BaseModel):
    media_type: Literal["image", "video", "audio", "3d", "compute"]
    representation_type: str = Field(min_length=1, max_length=80)
    title: str = Field(default="", max_length=240)
    description: str = Field(default="", max_length=2000)
    project_id: UUID | None = None
    partner_asset_id: str | None = Field(default=None, max_length=240)
    version: int = Field(default=1, ge=1)
    parent_asset_id: UUID | None = None
    visibility: Literal["private", "project", "authorized"] = "private"
    rights_status: Literal["granted", "revoked", "unknown"] = "unknown"
    rights: dict[str, Any] = Field(default_factory=dict)
    model_profile: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    content_fingerprint: str | None = Field(default=None, max_length=256)
    exact_request_fingerprint: str | None = Field(default=None, max_length=256)


class AssetSearchRequest(BaseModel):
    query: str = Field(default="", max_length=2000)
    project_id: UUID | None = None
    media_type: str | None = None
    limit: int = Field(default=30, ge=1, le=100)


class ReuseEvaluateRequest(BaseModel):
    mode: Literal["exact", "adapt", "compute"]
    request_fingerprint: str = Field(min_length=16, max_length=256)
    asset_id: UUID | None = None
    model_profile: dict[str, Any] = Field(default_factory=dict)
    operation: str = Field(default="", max_length=80)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def index_asset(owner_id: str, request: AssetIndexRequest) -> dict:
    if request.rights_status == "granted" and not str(request.rights.get("grant_reference", "")).strip():
        raise ValueError("Un droit explicite avec grant_reference est requis pour indexer un actif réutilisable.")
    asset_id = new_id()
    with transaction() as db:
        if request.project_id:
            project = db.execute("SELECT id FROM public.projects WHERE id=?::uuid AND user_id=?::uuid", (str(request.project_id), owner_id)).fetchone()
            if not project:
                raise ValueError("Projet introuvable ou non autorisé.")
        if request.parent_asset_id:
            parent = db.execute("SELECT id FROM memory_assets WHERE id=?::uuid AND owner_id=?::uuid AND active=true AND rights_status='granted'", (str(request.parent_asset_id), owner_id)).fetchone()
            if not parent:
                raise ValueError("L’actif parent est indisponible ou ses droits ne permettent pas sa réutilisation.")
        db.execute(
            "INSERT INTO memory_assets(id,owner_id,project_id,partner_asset_id,media_type,representation_type,title,description,version,parent_asset_id,visibility,rights_status,rights_json,model_profile,metadata,content_fingerprint,exact_request_fingerprint,active) VALUES(?::uuid,?::uuid,?::uuid,?,?,?,?,?,? ,?::uuid,?,?,?,?,?,?,?,true)",
            (asset_id, owner_id, str(request.project_id) if request.project_id else None, request.partner_asset_id, request.media_type, request.representation_type, request.title, request.description, request.version, str(request.parent_asset_id) if request.parent_asset_id else None, request.visibility, request.rights_status, _json(request.rights), _json(request.model_profile), _json(request.metadata), request.content_fingerprint, request.exact_request_fingerprint),
        )
        db.execute("INSERT INTO public.security_events(user_id,action,detail) VALUES(?::uuid,'memory.asset.indexed',?)", (owner_id, asset_id))
    return get_asset(owner_id, asset_id) or {}


def _row(row) -> dict | None:
    if not row:
        return None
    result = dict(row)
    for key in ("rights_json", "model_profile", "metadata"):
        value = result.pop(key, None)
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = {}
        result["rights" if key == "rights_json" else key] = value or {}
    return result


def get_asset(owner_id: str, asset_id: str) -> dict | None:
    with closing(connect()) as db:
        row = db.execute("SELECT * FROM memory_assets WHERE id=?::uuid AND owner_id=?::uuid AND active=true", (asset_id, owner_id)).fetchone()
    return _row(row)


def search_assets(owner_id: str, request: AssetSearchRequest) -> list[dict]:
    clauses = ["owner_id=?::uuid", "active=true", "rights_status='granted'"]
    params: list[Any] = [owner_id]
    if request.project_id:
        clauses.append("project_id=?::uuid")
        params.append(str(request.project_id))
    if request.media_type:
        clauses.append("media_type=?")
        params.append(request.media_type)
    if request.query.strip():
        clauses.append("(title ILIKE ? OR description ILIKE ?)")
        term = f"%{request.query.strip()}%"
        params.extend([term, term])
    params.append(request.limit)
    with closing(connect()) as db:
        rows = db.execute(f"SELECT * FROM memory_assets WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC,id LIMIT ?", params).fetchall()
    return [_row(row) for row in rows]


def decide_reuse(asset: dict | None, request: ReuseEvaluateRequest) -> dict:
    status = "none"
    reason = "Aucun actif autorisé correspondant n’a été fourni."
    if asset:
        exact = bool(asset.get("exact_request_fingerprint") and asset["exact_request_fingerprint"] == request.request_fingerprint)
        compatible = bool(request.model_profile) and asset.get("model_profile") == request.model_profile
        if asset.get("rights_status") != "granted":
            reason = "Les droits de réutilisation sont absents ou révoqués."
        elif request.mode == "exact" and exact:
            status, reason = "exact", "Empreinte de demande identique et droits actifs."
        elif request.mode == "adapt" and request.operation and asset.get("media_type") in {"image", "video", "audio", "3d"}:
            status, reason = "adaptation_candidate", "Actif autorisé proposé comme référence; le moteur doit confirmer l’opération et la qualité."
        elif request.mode == "compute" and compatible and asset.get("representation_type") in {"latent", "runtime_cache", "kv_cache"}:
            status, reason = "compute_candidate", "Profil de modèle identique; le runtime partenaire doit confirmer les conditions d’exécution avant lecture."
        elif request.mode == "compute":
            reason = "Compatibilité de calcul non démontrée; le calcul standard reste requis."
        else:
            reason = "Aucune correspondance exacte démontrée; une génération indépendante reste disponible."
    return {"mode": request.mode, "status": status, "asset_id": asset["id"] if asset else None, "rights_status": asset.get("rights_status", "unknown") if asset else "unknown", "reason": reason, "generation_fallback": status == "none", "runtime_execution": False}


def evaluate_reuse(owner_id: str, request: ReuseEvaluateRequest) -> dict:
    asset = get_asset(owner_id, str(request.asset_id)) if request.asset_id else None
    result = decide_reuse(asset, request)
    with transaction() as db:
        db.execute("INSERT INTO public.security_events(user_id,action,detail) VALUES(?::uuid,'memory.reuse.evaluated',?)", (owner_id, _json(result)))
    return result


def revoke_asset(owner_id: str, asset_id: str) -> bool:
    with transaction() as db:
        result = db.execute("UPDATE memory_assets SET active=false,rights_status='revoked',updated_at=now() WHERE id=?::uuid AND owner_id=?::uuid AND active=true RETURNING id", (asset_id, owner_id)).fetchone()
        if result:
            db.execute("INSERT INTO public.security_events(user_id,action,detail) VALUES(?::uuid,'memory.asset.revoked',?)", (owner_id, asset_id))
    return bool(result)


