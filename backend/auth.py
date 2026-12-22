from __future__ import annotations

import httpx
from fastapi import Depends, Header, HTTPException

from .config import settings


async def current_user(authorization: str | None = Header(default=None)) -> str:
    if not all((settings.supabase_url, settings.supabase_anon_key, settings.supabase_service_role_key, settings.database_url)):
        raise HTTPException(status_code=503, detail="Configure SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY et UPAI_DATABASE_URL dans .env.")
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Connexion requise.")
    token = authorization[7:].strip()
    if not token or len(token) > 8192:
        raise HTTPException(status_code=401, detail="Session invalide.")
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(
                f"{settings.supabase_url}/auth/v1/user",
                headers={"apikey": settings.supabase_anon_key, "Authorization": f"Bearer {token}"},
            )
        if response.status_code != 200:
            raise HTTPException(status_code=401, detail="Session expirée ou invalide.")
        payload = response.json()
        user_id = payload.get("id") if isinstance(payload, dict) else None
        if not isinstance(user_id, str) or len(user_id) > 128:
            raise HTTPException(status_code=401, detail="Session invalide.")
        return user_id
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Service d’authentification indisponible.") from exc


UserId = Depends(current_user)
