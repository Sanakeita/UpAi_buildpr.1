ALTER TABLE upai_backend.media
  ADD COLUMN duration_seconds double precision
  CHECK (duration_seconds IS NULL OR duration_seconds > 0);
