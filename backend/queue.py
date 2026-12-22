from __future__ import annotations

import asyncio
import logging
from contextlib import closing

from . import credits
from .pipeline import process_job
from .storage import connect, new_id, now

logger = logging.getLogger(__name__)


class JobQueue:
    def __init__(self, concurrency: int = 3):
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.concurrency = concurrency
        self.workers: list[asyncio.Task] = []
        self.stopping = False

    async def start(self) -> None:
        self.stopping = False
        stamp = now()
        # Only recover stale claims. A new API instance must not change the state
        # of work still owned by another live instance.
        with closing(connect()) as db:
            db.execute(
                "UPDATE jobs SET state='reconciliation',error='Le serveur a redémarré pendant la tâche. Vérifie le fournisseur avant toute nouvelle demande.',worker_claim_token=NULL,worker_claim_until=NULL,updated_at=? "
                "WHERE state IN ('submitting','running','finalizing') AND (worker_claim_until IS NULL OR worker_claim_until<?)",
                (stamp, stamp),
            )
            rows = db.execute(
                "SELECT id FROM jobs WHERE state='queued' AND (worker_claim_until IS NULL OR worker_claim_until<?) ORDER BY created_at",
                (stamp,),
            ).fetchall()
        for row in rows:
            await self.queue.put(row["id"])
        self.workers = [asyncio.create_task(self._worker()) for _ in range(self.concurrency)]

    async def stop(self) -> None:
        self.stopping = True
        for _ in self.workers:
            await self.queue.put("")
        await asyncio.gather(*self.workers, return_exceptions=True)
        self.workers.clear()

    async def enqueue(self, job_id: str) -> None:
        await self.queue.put(job_id)

    async def _worker(self) -> None:
        while True:
            job_id = await self.queue.get()
            try:
                if not job_id:
                    return
                worker_claim_token = new_id()
                try:
                    job = credits.claim_queued_job(job_id, worker_claim_token)
                except Exception:
                    if not self.stopping:
                        await asyncio.sleep(1)
                        await self.queue.put(job_id)
                    continue
                if not job:
                    continue
                heartbeat = asyncio.create_task(self._heartbeat(job_id, worker_claim_token))
                try:
                    await process_job(job)
                except Exception:
                    logger.exception("Job %s escaped its processing handler", job_id)
                    try:
                        credits.settle(
                            job["user_id"], job_id, "reconciliation",
                            error="Résultat à vérifier avec le fournisseur.",
                        )
                    except Exception:
                        logger.exception("Job %s could not be marked for reconciliation", job_id)
                finally:
                    heartbeat.cancel()
                    try:
                        await heartbeat
                    except asyncio.CancelledError:
                        pass
            finally:
                self.queue.task_done()

    async def _heartbeat(self, job_id: str, worker_claim_token: str) -> None:
        while True:
            await asyncio.sleep(45)
            try:
                if not credits.renew_worker_claim(job_id, worker_claim_token):
                    return
            except Exception:
                # A transient DB interruption must not cause a provider request
                # to be replayed. Startup recovery will reconcile an expired claim.
                return


jobs = JobQueue()
