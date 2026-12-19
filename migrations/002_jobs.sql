CREATE TABLE jobs (
 id INTEGER PRIMARY KEY,
 shot_id INTEGER REFERENCES shots(id),
 stage INTEGER NOT NULL CHECK(stage BETWEEN 1 AND 5),
 task_key TEXT NOT NULL UNIQUE,
 priority INTEGER NOT NULL DEFAULT 100,
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN
 ('pending','running','paused','cancelled','done','unknown','failed')),
 manual INTEGER NOT NULL DEFAULT 0 CHECK(manual IN (0,1)),
 next_at INTEGER NOT NULL DEFAULT 0,
 token TEXT, expires INTEGER,
 retries INTEGER NOT NULL DEFAULT 0,
 CHECK ((state='running')=(token IS NOT NULL)),
 CHECK ((token IS NULL)=(expires IS NULL))
) STRICT;
CREATE INDEX jobs_ready ON jobs(state,stage,next_at,priority,id);
CREATE INDEX jobs_expiry ON jobs(expires) WHERE state='running';
CREATE TABLE remote_jobs (
 job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
 request_key TEXT NOT NULL UNIQUE,
 remote_id TEXT,
 phase TEXT NOT NULL CHECK(phase IN ('submitting','submitted','unknown','verified'))
) STRICT;
CREATE TABLE job_events (
 id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
 state TEXT NOT NULL, detail TEXT NOT NULL, created_at INTEGER NOT NULL DEFAULT (unixepoch())
) STRICT;
CREATE INDEX events_job ON job_events(job_id,id);
ALTER TABLE api_providers ADD COLUMN capabilities TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(capabilities) AND json_type(capabilities)='array');
ALTER TABLE api_providers ADD COLUMN cost_class TEXT NOT NULL DEFAULT 'unknown' CHECK(cost_class IN ('unknown','local','free','paid'));
INSERT INTO system_settings(key,value) VALUES
 ('auto_start_video',0),('workspace_warn_percent',75),('workspace_stop_percent',85),
 ('workspace_reserve_gb',2)
ON CONFLICT(key) DO NOTHING;
PRAGMA user_version=2;
