PRAGMA journal_mode = WAL;
PRAGMA synchronous = FULL;
PRAGMA foreign_keys = ON;
BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS shots (
    id INTEGER PRIMARY KEY,
    episode_id TEXT NOT NULL,
    shot_no INTEGER NOT NULL CHECK (shot_no >= 0),
    input_type TEXT NOT NULL CHECK (input_type IN ('text','image','video')),
    input_source TEXT NOT NULL,
    status TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    storyboard_json TEXT CHECK (json_valid(storyboard_json)),
    prompt_json TEXT CHECK (json_valid(prompt_json)),
    resume_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(resume_json)),
    retry_count INTEGER NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
    qc_round INTEGER NOT NULL DEFAULT 0 CHECK (qc_round >= 0),
    next_run_at INTEGER NOT NULL DEFAULT 0,
    lock_token TEXT,
    lock_until INTEGER,
    is_locked INTEGER GENERATED ALWAYS AS (lock_token IS NOT NULL) VIRTUAL,
    confirmed_at INTEGER,
    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
    CHECK ((lock_token IS NULL) = (lock_until IS NULL)),
    UNIQUE (episode_id, shot_no)
) STRICT;
CREATE INDEX IF NOT EXISTS shots_queue ON shots(status, priority, id, next_run_at) WHERE lock_token IS NULL;
CREATE INDEX IF NOT EXISTS shots_expiry ON shots(lock_until) WHERE lock_token IS NOT NULL;

CREATE TABLE IF NOT EXISTS world_bible (
    id INTEGER PRIMARY KEY,
    entity_name TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    reference_image_path TEXT,
    physical_state TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
    UNIQUE (entity_name, entity_type)
) STRICT;

CREATE TABLE IF NOT EXISTS director_rulebook (
    id INTEGER PRIMARY KEY,
    category TEXT NOT NULL CHECK (category IN ('visual','audio')),
    rule_text TEXT NOT NULL,
    source_feedback TEXT,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1))
) STRICT;
CREATE INDEX IF NOT EXISTS rules_active ON director_rulebook(category) WHERE enabled=1;

CREATE TABLE IF NOT EXISTS asset_versions (
    id INTEGER PRIMARY KEY,
    shot_id INTEGER NOT NULL REFERENCES shots(id),
    parent_id INTEGER REFERENCES asset_versions(id),
    asset_type TEXT NOT NULL CHECK (asset_type IN ('image','video','audio','final')),
    version_no INTEGER NOT NULL CHECK (version_no > 0),
    variant_label TEXT,
    file_path TEXT NOT NULL,
    sources_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(sources_json)),
    prompt TEXT,
    seed TEXT, -- Preserve unsigned 64-bit seeds exactly.
    qc_score REAL CHECK (qc_score BETWEEN 0 AND 10),
    hard_check_passed INTEGER CHECK (hard_check_passed IN (0,1)),
    qc_feedback_json TEXT CHECK (json_valid(qc_feedback_json)),
    is_best_so_far INTEGER NOT NULL DEFAULT 0 CHECK (is_best_so_far IN (0,1)),
    is_final_selected INTEGER NOT NULL DEFAULT 0 CHECK (is_final_selected IN (0,1)),
    archive_path TEXT,
    archive_status TEXT NOT NULL DEFAULT 'local' CHECK (archive_status IN ('local','copying','verified','failed')),
    cleanup_status TEXT NOT NULL DEFAULT 'kept' CHECK (cleanup_status IN ('kept','pending','deleted','failed')),
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    UNIQUE (shot_id, asset_type, version_no)
) STRICT;
CREATE UNIQUE INDEX IF NOT EXISTS asset_best ON asset_versions(shot_id, asset_type) WHERE is_best_so_far=1;
CREATE UNIQUE INDEX IF NOT EXISTS asset_selected ON asset_versions(shot_id, asset_type) WHERE is_final_selected=1;
CREATE INDEX IF NOT EXISTS asset_parent ON asset_versions(parent_id);
CREATE INDEX IF NOT EXISTS asset_storage ON asset_versions(cleanup_status, archive_status);

CREATE TABLE IF NOT EXISTS api_providers (
    id INTEGER PRIMARY KEY,
    stage TEXT NOT NULL,
    provider TEXT NOT NULL,
    model_name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    api_key_ref TEXT,
    priority INTEGER NOT NULL DEFAULT 100,
    cooldown_until INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
    UNIQUE (stage, provider, model_name, base_url)
) STRICT;
CREATE INDEX IF NOT EXISTS api_route ON api_providers(stage, priority, id, cooldown_until) WHERE enabled=1;

CREATE TABLE IF NOT EXISTS system_settings (
    key TEXT PRIMARY KEY,
    value INTEGER NOT NULL,
    CHECK (CASE key
        WHEN 'allow_cloud_video_fallback' THEN value IN (0,1)
        WHEN 'require_storyboard_approval' THEN value IN (0,1)
        WHEN 'max_qc_rounds' THEN value BETWEEN 2 AND 100
        WHEN 'rate_limit_sleep_sec' THEN value >= 0
        WHEN 'sd_card_warn_percent' THEN value BETWEEN 1 AND 100
        ELSE 1 END)
) STRICT;
INSERT INTO system_settings(key, value) VALUES
    ('comfyui_port', 8188),
    ('allow_cloud_video_fallback', 0),
    ('require_storyboard_approval', 0),
    ('max_qc_rounds', 4),
    ('rate_limit_sleep_sec', 10),
    ('sd_card_warn_percent', 85)
ON CONFLICT(key) DO NOTHING;
COMMIT;
