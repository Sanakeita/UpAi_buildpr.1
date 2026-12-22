ALTER TABLE upai_backend.jobs
  ADD COLUMN worker_claim_token text,
  ADD COLUMN worker_claim_until double precision;

CREATE INDEX jobs_claimable ON upai_backend.jobs(state, worker_claim_until, created_at);
