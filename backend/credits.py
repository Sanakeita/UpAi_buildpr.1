from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime, timezone

from .config import settings
from .storage import new_id, now, row_dict, transaction


PACK_CREDITS_PER_USD = 7
PACK_AMOUNTS_USD = (5, 9, 13, 17, 20, 21, *range(25, 198, 4), 200)


def pack_credits(amount_usd: int) -> int | None:
    """Apply the budget values and seven-credits-per-dollar rule from UPAI."""
    if amount_usd not in PACK_AMOUNTS_USD:
        return None
    return amount_usd * PACK_CREDITS_PER_USD


def pack_tier(amount_usd: int) -> str | None:
    if amount_usd not in PACK_AMOUNTS_USD:
        return None
    if amount_usd < 20:
        return "basic"
    if amount_usd <= 100:
        return "creator"
    return "ultimate"


def _is_admin(db, user_id: str) -> bool:
    row = db.execute(
        "SELECT EXISTS(SELECT 1 FROM public.user_roles WHERE user_id=?::uuid AND role='admin') AS is_admin",
        (user_id,),
    ).fetchone()
    return bool(row and row["is_admin"])


def is_admin(user_id: str) -> bool:
    with closing(connect()) as db:
        return _is_admin(db, user_id)


def adjust_credit_partition(daily: int, paid: int, delta: int) -> tuple[int, int, int]:
    if delta == 0 or delta < -100_000 or delta > 100_000:
        raise ValueError("L’ajustement doit être entre −100 000 et 100 000, hors zéro.")
    if daily < 0 or daily > settings.daily_credits or paid < 0:
        raise ValueError("Le portefeuille de crédits est invalide.")
    total = daily + paid + delta
    if total < 0 or total > 1_000_000:
        raise ValueError("Le solde obtenu doit rester entre 0 et 1 000 000 crédits.")
    if delta >= 0:
        return daily, paid + delta, total
    reduction = -delta
    paid_reduction = min(paid, reduction)
    daily_reduction = reduction - paid_reduction
    return daily - daily_reduction, paid - paid_reduction, total


def set_admin_role(actor_id: str, target_id: str, enabled: bool) -> None:
    with transaction() as db:
        if not _is_admin(db, actor_id):
            raise PermissionError("Accès administrateur requis.")
        db.execute("LOCK TABLE public.user_roles IN EXCLUSIVE MODE")
        if not _is_admin(db, actor_id):
            raise PermissionError("Accès administrateur requis.")
        if not db.execute("SELECT 1 FROM public.profiles WHERE id=?::uuid", (target_id,)).fetchone():
            raise LookupError("Utilisateur introuvable.")
        if not enabled and actor_id == target_id:
            raise ValueError("Utilise un autre compte administrateur pour modifier ton rôle.")
        target_is_admin = _is_admin(db, target_id)
        if enabled:
            db.execute(
                "INSERT INTO public.user_roles(user_id,role) VALUES(?::uuid,'admin') ON CONFLICT(user_id,role) DO NOTHING",
                (target_id,),
            )
        elif target_is_admin:
            count = db.execute(
                "SELECT count(*) AS count FROM public.user_roles WHERE role='admin'"
            ).fetchone()["count"]
            if count <= 1:
                raise ValueError("Le dernier rôle administrateur ne peut pas être retiré.")
            db.execute(
                "DELETE FROM public.user_roles WHERE user_id=?::uuid AND role='admin'",
                (target_id,),
            )
        if target_is_admin != enabled:
            db.execute(
                "INSERT INTO public.security_events(user_id,action,detail) VALUES(?::uuid,'admin_role_changed',?)",
                (target_id, f"actor={actor_id};admin={str(enabled).lower()}"),
            )


def admin_adjust_credits(actor_id: str, target_id: str, delta: int) -> dict[str, int]:
    with transaction() as db:
        if not _is_admin(db, actor_id):
            raise PermissionError("Accès administrateur requis.")
        db.execute("LOCK TABLE public.user_roles IN SHARE MODE")
        if not _is_admin(db, actor_id):
            raise PermissionError("Accès administrateur requis.")
        if not db.execute("SELECT 1 FROM public.profiles WHERE id=?::uuid", (target_id,)).fetchone():
            raise LookupError("Utilisateur introuvable.")
        _renew(db, target_id)
        wallet = db.execute(
            "SELECT daily_balance,paid_balance,renewed_on FROM public.credit_wallets WHERE user_id=?::uuid FOR UPDATE",
            (target_id,),
        ).fetchone()
        daily, paid, total = adjust_credit_partition(
            int(wallet["daily_balance"]), int(wallet["paid_balance"]), delta
        )
        db.execute(
            "UPDATE public.credit_wallets SET daily_balance=?,paid_balance=?,balance=? WHERE user_id=?::uuid",
            (daily, paid, total, target_id),
        )
        db.execute(
            "INSERT INTO public.security_events(user_id,action,detail) VALUES(?::uuid,'admin_credit_adjusted',?)",
            (target_id, f"actor={actor_id};delta={delta}"),
        )
        return {"daily": daily, "paid": paid, "total": total}


def _renew(db, user_id: str) -> None:
    today = datetime.now(timezone.utc).date()
    db.execute("INSERT INTO public.credit_wallets(user_id) VALUES(?::uuid) ON CONFLICT(user_id) DO NOTHING", (user_id,))
    wallet = db.execute(
        "SELECT balance,daily_balance,paid_balance,renewed_on FROM public.credit_wallets WHERE user_id=?::uuid FOR UPDATE",
        (user_id,),
    ).fetchone()
    renewed = wallet["renewed_on"].date() if hasattr(wallet["renewed_on"], "date") else datetime.fromisoformat(str(wallet["renewed_on"])).date()
    if renewed < today:
        db.execute(
            "UPDATE public.credit_wallets SET daily_balance=?,balance=paid_balance+?,renewed_on=?::date WHERE user_id=?::uuid",
            (settings.daily_credits, settings.daily_credits, today.isoformat(), user_id),
        )


def balance(user_id: str) -> dict[str, int | bool]:
    with transaction() as db:
        _renew(db, user_id)
        wallet = db.execute("SELECT balance,daily_balance,paid_balance FROM public.credit_wallets WHERE user_id=?::uuid", (user_id,)).fetchone()
        return {"daily": int(wallet["daily_balance"]), "paid": int(wallet["paid_balance"]), "total": int(wallet["balance"]), "unlimited": _is_admin(db, user_id)}


def reserve_in_transaction(db, user_id: str, request_key: str, provider: str, cost: int, request: dict) -> tuple[dict, bool]:
    if cost < 0:
        raise ValueError("Le coût de cette tâche est mal configuré.")
    db.execute("SELECT pg_advisory_xact_lock(hashtext(?), hashtext(?))", (user_id, request_key))
    existing = db.execute("SELECT * FROM jobs WHERE user_id=? AND request_key=?", (user_id, request_key)).fetchone()
    if existing:
        return row_dict(existing) or {}, False
    _renew(db, user_id)
    wallet = db.execute(
        "SELECT balance,daily_balance,paid_balance,renewed_on FROM public.credit_wallets WHERE user_id=?::uuid FOR UPDATE",
        (user_id,),
    ).fetchone()
    is_admin = _is_admin(db, user_id)
    charge = 0 if is_admin else cost
    if charge > wallet["balance"]:
        raise ValueError("Solde de crédits insuffisant.")
    daily_debit = min(charge, int(wallet["daily_balance"]))
    paid_debit = charge - daily_debit
    if charge:
        db.execute(
            "UPDATE public.credit_wallets SET daily_balance=daily_balance-?,paid_balance=paid_balance-?,balance=balance-? WHERE user_id=?::uuid",
            (daily_debit, paid_debit, charge, user_id),
        )
    credit_day = wallet["renewed_on"].isoformat() if hasattr(wallet["renewed_on"], "isoformat") else str(wallet["renewed_on"])
    job_id = new_id()
    stamp = now()
    db.execute(
        "INSERT INTO jobs(id,user_id,request_key,provider,state,progress,cost,daily_debit,paid_debit,credit_day,request_json,created_at,updated_at) VALUES(?,?,?,?, 'queued',0,?,?,?,?,?,?,?)",
        (job_id, user_id, request_key, provider, charge, daily_debit, paid_debit, credit_day, json.dumps(request, ensure_ascii=False), stamp, stamp),
    )
    job = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    return row_dict(job) or {}, True


def claim_queued_job(job_id: str, worker_claim_token: str, lease_seconds: int = 180) -> dict | None:
    stamp = now()
    with transaction() as db:
        job = db.execute(
            "UPDATE jobs SET state='submitting',progress=1,worker_claim_token=?,worker_claim_until=?,updated_at=? "
            "WHERE id=? AND state='queued' AND (worker_claim_until IS NULL OR worker_claim_until<?) RETURNING *",
            (worker_claim_token, stamp + lease_seconds, stamp, job_id, stamp),
        ).fetchone()
        return row_dict(job)


def renew_worker_claim(job_id: str, worker_claim_token: str, lease_seconds: int = 180) -> bool:
    stamp = now()
    with transaction() as db:
        cursor = db.execute(
            "UPDATE jobs SET worker_claim_until=?,updated_at=? WHERE id=? AND worker_claim_token=? "
            "AND state IN ('submitting','running','finalizing')",
            (stamp + lease_seconds, stamp, job_id, worker_claim_token),
        )
        return cursor.rowcount == 1


def settle(user_id: str, job_id: str, state: str, *, error: str | None = None, remote_id: str | None = None, progress: int | None = None) -> dict | None:
    with transaction() as db:
        job = db.execute("SELECT * FROM jobs WHERE id=? AND user_id=? FOR UPDATE", (job_id, user_id)).fetchone()
        if job is None:
            return None
        if job["state"] in {"completed", "failed"}:
            return row_dict(job)
        fields = ["state=?", "updated_at=?"]
        values: list[object] = [state, now()]
        if error is not None:
            fields.append("error=?")
            values.append(error[:800])
        if remote_id is not None:
            fields.append("remote_id=?")
            values.append(remote_id)
        if progress is not None:
            fields.append("progress=?")
            values.append(max(0, min(100, progress)))
        if state in {"failed", "reconciliation"}:
            fields.extend(("worker_claim_token=NULL", "worker_claim_until=NULL"))
        if state == "failed" and job["state"] not in {"failed", "completed"}:
            wallet = db.execute(
                "SELECT renewed_on FROM public.credit_wallets WHERE user_id=?::uuid FOR UPDATE",
                (user_id,),
            ).fetchone()
            if wallet:
                current_day = wallet["renewed_on"].isoformat() if hasattr(wallet["renewed_on"], "isoformat") else str(wallet["renewed_on"])
                daily_refund = job["daily_debit"] if current_day == job["credit_day"] else 0
                paid_refund = job["paid_debit"]
                if daily_refund or paid_refund:
                    db.execute(
                        "UPDATE public.credit_wallets SET daily_balance=LEAST(?,daily_balance+?),paid_balance=paid_balance+?,balance=balance+?+? WHERE user_id=?::uuid",
                        (settings.daily_credits, daily_refund, paid_refund, daily_refund, paid_refund, user_id),
                    )
        values.extend((job_id, user_id))
        db.execute(f"UPDATE jobs SET {','.join(fields)} WHERE id=? AND user_id=?", values)
        return row_dict(db.execute("SELECT * FROM jobs WHERE id=? AND user_id=?", (job_id, user_id)).fetchone())


def claim_finalization(user_id: str, job_id: str, lease_seconds: int = 300) -> bool:
    stamp = now()
    with transaction() as db:
        cursor = db.execute(
            "UPDATE jobs SET state='finalizing',finalization_lease_until=?,updated_at=? WHERE id=? AND user_id=? AND state IN ('running','reconciliation') AND (finalization_lease_until IS NULL OR finalization_lease_until<?)",
            (stamp + lease_seconds, stamp, job_id, user_id, stamp),
        )
        return cursor.rowcount == 1


def release_finalization(user_id: str, job_id: str) -> bool:
    with transaction() as db:
        cursor = db.execute(
            "UPDATE jobs SET state='running',finalization_lease_until=NULL,updated_at=? WHERE id=? AND user_id=? AND state='finalizing'",
            (now(), job_id, user_id),
        )
        return cursor.rowcount == 1


def save_job_request(user_id: str, job_id: str, request: dict, *, remote_id: str | None = None, progress: int | None = None) -> None:
    with transaction() as db:
        fields = ["request_json=?", "updated_at=?"]
        values: list[object] = [json.dumps(request, ensure_ascii=False), now()]
        if remote_id is not None:
            fields.append("remote_id=?")
            values.append(remote_id)
        if progress is not None:
            fields.append("progress=?")
            values.append(max(0, min(100, progress)))
        values.extend((job_id, user_id))
        db.execute(f"UPDATE jobs SET {','.join(fields)} WHERE id=? AND user_id=?", values)


def record_finalization_artifacts(user_id: str, job_id: str, media: list[dict]) -> None:
    artifacts = json.dumps(
        [{key: item.get(key) for key in ("id", "path", "file_name", "mime_type", "byte_size", "duration_seconds")} for item in media],
        ensure_ascii=False,
    )
    with transaction() as db:
        cursor = db.execute(
            "UPDATE jobs SET artifacts_json=?,updated_at=? WHERE id=? AND user_id=? AND state='finalizing' AND finalization_lease_until>?",
            (artifacts, now(), job_id, user_id, now()),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("La réservation de finalisation a expiré avant la sauvegarde du média.")


def commit_media_and_completion(user_id: str, job_id: str, media: list[dict]) -> dict | None:
    if not media:
        raise ValueError("At least one result is required")
    with transaction() as db:
        job = db.execute("SELECT * FROM jobs WHERE id=? AND user_id=? AND state='finalizing' FOR UPDATE", (job_id, user_id)).fetchone()
        if job is None or job["finalization_lease_until"] is None or job["finalization_lease_until"] < now():
            return None
        request = json.loads(job["request_json"])
        project_id = request.get("project_id")
        for result in media:
            media_kind = result["mime_type"].split("/", 1)[0]
            db.execute(
                "INSERT INTO media(id,user_id,project_id,job_id,path,file_name,mime_type,byte_size,duration_seconds,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (result["id"], user_id, project_id, job_id, result["path"], result["file_name"], result["mime_type"], result["byte_size"], result.get("duration_seconds"), now()),
            )
            db.execute(
                "INSERT INTO public.media(id,user_id,project_id,job_id,kind,name,storage_path,mime_type,size_bytes,prompt,format,quality,model) VALUES(?::uuid,?::uuid,?::uuid,NULL,?,?,?,?,?,?,?,?,?)",
                (
                    result["id"], user_id, project_id, media_kind, result["file_name"], result["path"],
                    result["mime_type"], result["byte_size"], request.get("prompt") or request.get("text", ""),
                    request.get("aspect_ratio", ""), request.get("model_quality", ""), job["provider"],
                ),
            )
        media_id = media[0]["id"]
        stamp = now()
        db.execute("UPDATE jobs SET state='completed',progress=100,result_media_id=?,artifacts_json='[]',error=NULL,finalization_lease_until=NULL,worker_claim_token=NULL,worker_claim_until=NULL,updated_at=? WHERE id=? AND user_id=?", (media_id, stamp, job_id, user_id))
        db.execute("INSERT INTO notifications(id,user_id,job_id,message,created_at) VALUES(?,?,?,?,?) ON CONFLICT(job_id) DO NOTHING", (new_id(), user_id, job_id, "Votre média est prêt.", stamp))
        return row_dict(db.execute("SELECT * FROM jobs WHERE id=? AND user_id=?", (job_id, user_id)).fetchone())


def commit_voice_profile(
    user_id: str,
    job_id: str,
    worker_claim_token: str,
    provider: str,
    provider_voice_id: str,
    name: str,
    source: str,
    profile_state: str,
    message: str,
) -> dict | None:
    stamp = now()
    profile_id = new_id()
    with transaction() as db:
        job = db.execute("SELECT * FROM jobs WHERE id=? AND user_id=? FOR UPDATE", (job_id, user_id)).fetchone()
        if job is None:
            return None
        if job["state"] == "completed":
            return row_dict(job)
        if job["state"] not in {"submitting", "running"} or job["worker_claim_token"] != worker_claim_token:
            return None
        db.execute(
            "INSERT INTO voice_profiles(id,user_id,job_id,provider,provider_voice_id,name,source,state,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (profile_id, user_id, job_id, provider, provider_voice_id, name, source, profile_state, stamp),
        )
        db.execute(
            "UPDATE jobs SET state='completed',progress=100,error=NULL,updated_at=?,finalization_lease_until=NULL,worker_claim_token=NULL,worker_claim_until=NULL WHERE id=? AND user_id=?",
            (stamp, job_id, user_id),
        )
        db.execute("INSERT INTO notifications(id,user_id,job_id,message,created_at) VALUES(?,?,?,?,?) ON CONFLICT(job_id) DO NOTHING", (new_id(), user_id, job_id, message[:300], stamp))
        return row_dict(db.execute("SELECT * FROM jobs WHERE id=? AND user_id=?", (job_id, user_id)).fetchone())
