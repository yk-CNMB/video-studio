CREATE TABLE shot_plans(
 shot INTEGER PRIMARY KEY REFERENCES shots(id) ON DELETE CASCADE,
 scene INTEGER NOT NULL, beat INTEGER NOT NULL, goal_ms INTEGER NOT NULL,
 brief TEXT NOT NULL CHECK(json_valid(brief))
) STRICT;
CREATE TABLE workflows(
 id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('image','video')),
 node INTEGER NOT NULL REFERENCES compute_nodes(id), graph TEXT NOT NULL CHECK(json_valid(graph)),
 mapping TEXT NOT NULL CHECK(json_valid(mapping)), output TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 0
) STRICT;
CREATE UNIQUE INDEX workflow_active ON workflows(kind,node) WHERE active=1;
CREATE TABLE continuity(
 shot INTEGER PRIMARY KEY REFERENCES shots(id) ON DELETE CASCADE,
 notes TEXT NOT NULL DEFAULT '', use_previous INTEGER NOT NULL DEFAULT 1
) STRICT;
ALTER TABLE api_usage ADD COLUMN shot INTEGER REFERENCES shots(id) ON DELETE SET NULL;
ALTER TABLE api_usage ADD COLUMN stage TEXT;
CREATE TABLE production_limits(id INTEGER PRIMARY KEY CHECK(id=1),daily_calls INTEGER NOT NULL CHECK(daily_calls>=0));
INSERT INTO production_limits VALUES(1,0);
CREATE VIEW image_backlog AS
 SELECT s.project_id,s.id shot,CASE WHEN s.status GLOB 'IMAGE_*' THEN '图片' ELSE '分镜或提示词' END reason,
 CASE WHEN a.mode>0 AND s.needs_review=0 AND s.status NOT GLOB '*_REVIEW' AND a.due<=unixepoch()+3 THEN 1 ELSE 0 END runnable
 FROM shots s LEFT JOIN automation a ON a.shot=s.id
 WHERE s.project_id NOT IN (SELECT id FROM projects WHERE deleted_at IS NOT NULL)
 AND (s.status GLOB 'STORYBOARD_*' OR s.status GLOB 'PROMPT_*' OR s.status GLOB 'IMAGE_*')
 UNION ALL
 SELECT e.project_id,d.reserved_shot,'未确认分镜',0 FROM direction d JOIN episodes e ON e.id=d.episode JOIN projects p ON p.id=e.project_id
 WHERE p.deleted_at IS NULL AND d.state!='approved'
 UNION ALL
 SELECT s.project_id,j.shot_id,'前置任务',j.state IN ('running','unknown') OR (j.state='pending' AND a.mode>0 AND j.next_at<=unixepoch())
 FROM jobs j LEFT JOIN shots s ON s.id=j.shot_id LEFT JOIN automation a ON a.shot=s.id
 WHERE j.stage IN (1,2) AND j.state NOT IN ('cancelled','done')
 AND NOT EXISTS(SELECT 1 FROM projects p WHERE p.id=s.project_id AND p.deleted_at IS NOT NULL);
CREATE VIEW video_scope AS SELECT s.id,s.project_id,coalesce((
 SELECT json_extract(options,'$.image_priority') FROM step_config c WHERE c.stage='3' AND c.project_id=s.project_id
 AND (c.shot_id=s.id OR c.shot_id IS NULL) AND json_type(options,'$.image_priority') IS NOT NULL
 ORDER BY c.shot_id DESC LIMIT 1),'all') strategy FROM shots s;
CREATE VIEW blocked_video AS SELECT v.id FROM video_scope v WHERE EXISTS(
 SELECT 1 FROM image_backlog b WHERE v.strategy='all' OR (v.strategy='project' AND (b.project_id=v.project_id OR b.project_id IS NULL))
 OR (v.strategy='available' AND b.runnable=1));
DROP VIEW ready_video;
CREATE VIEW ready_video AS
 SELECT v.job,v.label,v.seed,v.batch,b.spec,b.frame,b.shot,a.file_path,
        json_extract(a.sources_json,'$.sha256') AS sha256,j.priority
 FROM video_variants v JOIN video_batches b ON v.batch=b.id
 JOIN jobs j ON v.job=j.id JOIN shots s ON s.id=b.shot
 JOIN asset_versions a ON a.id=b.frame AND a.shot_id=s.id
 WHERE NOT EXISTS(SELECT 1 FROM projects p WHERE p.id=s.project_id AND deleted_at IS NOT NULL)
 AND coalesce((SELECT enabled FROM step_config c WHERE c.stage='3' AND c.project_id=s.project_id
 AND (c.shot_id=s.id OR c.shot_id IS NULL) AND enabled IS NOT NULL ORDER BY c.shot_id DESC LIMIT 1),1)
 AND s.status='VIDEO_PENDING' AND s.needs_review=0 AND a.asset_type='image'
 AND a.is_final_selected=1 AND ((a.hard_check_passed=1 AND a.qc_score>=8)
 OR (s.entry_stage='3' AND s.input_type='image' AND a.file_path=s.input_source)) AND a.cleanup_status='kept'
 AND j.state='pending' AND j.stage=3 AND j.shot_id=s.id AND j.next_at<=unixepoch()
 AND v.asset IS NULL AND j.id IN (SELECT job FROM allowed_video)
 AND s.id NOT IN (SELECT id FROM blocked_video);
PRAGMA user_version=18;
