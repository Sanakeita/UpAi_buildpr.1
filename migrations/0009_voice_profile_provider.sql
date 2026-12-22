ALTER TABLE upai_backend.voice_profiles
  ADD COLUMN IF NOT EXISTS provider text NOT NULL DEFAULT 'runway';
