CREATE SCHEMA IF NOT EXISTS upai_backend;
REVOKE ALL ON SCHEMA upai_backend FROM PUBLIC, anon, authenticated;

CREATE TABLE upai_backend.jobs (
  id text PRIMARY KEY,
  user_id text NOT NULL,
  request_key text NOT NULL,
  provider text NOT NULL,
  state text NOT NULL,
  progress integer NOT NULL DEFAULT 0,
  cost integer NOT NULL,
  daily_debit integer NOT NULL,
  paid_debit integer NOT NULL,
  credit_day text NOT NULL,
  request_json text NOT NULL,
  artifacts_json text NOT NULL DEFAULT '[]',
  remote_id text,
  result_media_id text,
  error text,
  finalization_lease_until double precision,
  created_at double precision NOT NULL,
  updated_at double precision NOT NULL,
  UNIQUE(user_id, request_key)
);
CREATE TABLE upai_backend.media (
  id text PRIMARY KEY,
  user_id text NOT NULL,
  project_id text,
  job_id text,
  path text NOT NULL UNIQUE,
  file_name text NOT NULL,
  mime_type text NOT NULL,
  byte_size bigint NOT NULL,
  created_at double precision NOT NULL
);
CREATE TABLE upai_backend.notifications (
  id text PRIMARY KEY,
  user_id text NOT NULL,
  job_id text NOT NULL UNIQUE,
  message text NOT NULL,
  read_at double precision,
  created_at double precision NOT NULL
);
CREATE TABLE upai_backend.voice_profiles (
  id text PRIMARY KEY,
  user_id text NOT NULL,
  job_id text UNIQUE,
  provider_voice_id text NOT NULL,
  name text NOT NULL,
  source text NOT NULL,
  state text NOT NULL DEFAULT 'processing',
  created_at double precision NOT NULL,
  UNIQUE(user_id, provider_voice_id)
);
CREATE INDEX upai_backend.jobs_owner_created ON upai_backend.jobs(user_id, created_at DESC);
CREATE INDEX upai_backend.media_owner_created ON upai_backend.media(user_id, created_at DESC);
