CREATE TABLE video_workflows (
 node INTEGER PRIMARY KEY REFERENCES compute_nodes ON DELETE CASCADE,
 graph TEXT NOT NULL CHECK(json_valid(graph)),
 mapping TEXT NOT NULL CHECK(json_valid(mapping)),
 output TEXT NOT NULL,
 revision INTEGER NOT NULL DEFAULT 1
) STRICT;
CREATE TABLE video_batches (
 id INTEGER PRIMARY KEY,
 shot INTEGER NOT NULL REFERENCES shots,
 frame INTEGER NOT NULL UNIQUE REFERENCES asset_versions,
 spec TEXT NOT NULL CHECK(json_valid(spec)),
 created_at INTEGER NOT NULL DEFAULT(unixepoch())
) STRICT;
CREATE INDEX video_shot ON video_batches(shot,id);
CREATE TABLE video_variants (
 batch INTEGER NOT NULL REFERENCES video_batches,
 label TEXT NOT NULL CHECK(label IN ('V1','V2','V3')),
 seed INTEGER NOT NULL CHECK(seed>=0),
 job INTEGER NOT NULL UNIQUE REFERENCES jobs,
 asset INTEGER UNIQUE REFERENCES asset_versions,
 workflow_revision INTEGER,
 PRIMARY KEY(batch,label), UNIQUE(batch,seed)
) STRICT;
CREATE VIEW ready_video AS
 SELECT v.job,v.label,v.seed,v.batch,b.spec,b.frame,b.shot,a.file_path,
        json_extract(a.sources_json,'$.sha256') AS sha256,j.priority
 FROM video_variants v JOIN video_batches b ON v.batch=b.id
 JOIN jobs j ON v.job=j.id JOIN shots s ON s.id=b.shot
 JOIN asset_versions a ON a.id=b.frame AND a.shot_id=s.id
 WHERE s.status='VIDEO_PENDING' AND s.needs_review=0 AND a.asset_type='image'
 AND a.is_final_selected=1 AND a.hard_check_passed=1 AND a.qc_score>=8 AND a.cleanup_status='kept'
 AND j.state='pending' AND j.stage=3 AND j.shot_id=s.id AND j.next_at<=unixepoch()
 AND v.asset IS NULL AND (j.manual=1 OR EXISTS(
   SELECT 1 FROM system_settings WHERE key='auto_start_video' AND value=1))
 AND NOT EXISTS(SELECT 1 FROM jobs WHERE stage IN (1,2) AND state NOT IN ('cancelled','done'))
 AND NOT EXISTS(SELECT 1 FROM direction WHERE state!='approved')
 AND NOT EXISTS(SELECT 1 FROM shots WHERE status GLOB 'STORYBOARD_*'
   OR status GLOB 'PROMPT_*' OR status GLOB 'IMAGE_*');
PRAGMA user_version=10;
