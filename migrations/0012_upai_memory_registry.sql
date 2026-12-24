CREATE TABLE upai_backend.memory_assets (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id uuid NOT NULL,
  project_id uuid,
  partner_asset_id text,
  media_type text NOT NULL CHECK (media_type IN ('image','video','audio','3d','compute')),
  representation_type text NOT NULL,
  title text NOT NULL DEFAULT '',
  description text NOT NULL DEFAULT '',
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  parent_asset_id uuid REFERENCES upai_backend.memory_assets(id) ON DELETE SET NULL,
  visibility text NOT NULL DEFAULT 'private' CHECK (visibility IN ('private','project','authorized')),
  rights_status text NOT NULL DEFAULT 'unknown' CHECK (rights_status IN ('granted','revoked','unknown')),
  rights_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  model_profile jsonb NOT NULL DEFAULT '{}'::jsonb,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  content_fingerprint text,
  exact_request_fingerprint text,
  active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, owner_id),
  FOREIGN KEY (project_id, owner_id) REFERENCES public.projects(id, user_id) ON DELETE CASCADE,
  FOREIGN KEY (parent_asset_id) REFERENCES upai_backend.memory_assets(id) ON DELETE SET NULL
);

CREATE INDEX memory_assets_owner_recent ON upai_backend.memory_assets(owner_id, updated_at DESC) WHERE active = true;
CREATE INDEX memory_assets_project_recent ON upai_backend.memory_assets(owner_id, project_id, updated_at DESC) WHERE active = true;
CREATE INDEX memory_assets_exact_fingerprint ON upai_backend.memory_assets(owner_id, exact_request_fingerprint) WHERE active = true AND rights_status = 'granted';

COMMENT ON TABLE upai_backend.memory_assets IS 'Owner-scoped registry of authorized UPAI assets, provenance metadata and declared representations. Heavy/private files remain in the owner-scoped media store.';
