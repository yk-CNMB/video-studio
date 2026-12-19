ALTER TABLE projects ADD COLUMN deleted_at INTEGER;
ALTER TABLE shots ADD COLUMN project_id INTEGER REFERENCES projects;
ALTER TABLE shots ADD COLUMN entry_stage TEXT NOT NULL DEFAULT '1A';
ALTER TABLE shots ADD COLUMN final_id INTEGER REFERENCES compositions;
ALTER TABLE shots ADD COLUMN edit_seq INTEGER NOT NULL DEFAULT 0;
ALTER TABLE direction ADD COLUMN reserved_shot INTEGER REFERENCES shots;
ALTER TABLE entity_references ADD COLUMN active INTEGER NOT NULL DEFAULT 1;
ALTER TABLE director_rulebook ADD COLUMN template INTEGER NOT NULL DEFAULT 0;
UPDATE shots SET project_id=(SELECT project_id FROM episodes WHERE id=shots.story_episode),
 entry_stage=CASE input_type WHEN 'video' THEN '4' WHEN 'image' THEN '2' ELSE '1A' END;
CREATE INDEX project_shots ON shots(project_id,story_episode,shot_no);
CREATE TRIGGER shot_project AFTER INSERT ON shots WHEN NEW.story_episode IS NOT NULL
BEGIN
 SELECT CASE WHEN NEW.project_id IS NOT NULL AND NEW.project_id!=(SELECT project_id FROM episodes WHERE id=NEW.story_episode)
 THEN RAISE(ABORT,'project mismatch') END;
 UPDATE shots SET project_id=(SELECT project_id FROM episodes WHERE id=NEW.story_episode),
 entry_stage=CASE NEW.input_type WHEN 'video' THEN '4' WHEN 'image' THEN '2' ELSE NEW.entry_stage END WHERE id=NEW.id;
END;
CREATE TRIGGER shot_owner BEFORE UPDATE OF project_id,story_episode ON shots
WHEN NEW.project_id IS NOT (SELECT project_id FROM episodes WHERE id=NEW.story_episode)
BEGIN SELECT RAISE(ABORT,'project mismatch'); END;

CREATE TABLE step_config(
 project_id INTEGER NOT NULL REFERENCES projects,
 shot_id INTEGER REFERENCES shots, stage TEXT NOT NULL CHECK(stage IN ('1A','1B','2','3','4','5')),
 enabled INTEGER CHECK(enabled IN(0,1)), options TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(options))
) STRICT;
CREATE UNIQUE INDEX config_scope ON step_config(project_id,coalesce(shot_id,-1),stage);
CREATE TABLE step_logs(
 id INTEGER PRIMARY KEY,shot_id INTEGER NOT NULL REFERENCES shots,stage TEXT NOT NULL,
 action TEXT NOT NULL,provider TEXT,model TEXT,status TEXT NOT NULL,
 detail_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(detail_json)),error_message TEXT,
 created_at INTEGER NOT NULL DEFAULT(unixepoch())
) STRICT;
CREATE INDEX timeline ON step_logs(shot_id,stage,id DESC);
CREATE TABLE cleanup_queue(
 asset INTEGER PRIMARY KEY REFERENCES asset_versions,composition INTEGER NOT NULL REFERENCES compositions,
 digest TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'pending',error TEXT
) STRICT;
CREATE TRIGGER stage_audit AFTER UPDATE OF status ON shots WHEN OLD.status!=NEW.status
BEGIN
 INSERT INTO step_logs(shot_id,stage,action,status,detail_json) VALUES(NEW.id,
 CASE WHEN OLD.status LIKE 'STORYBOARD%' THEN '1A' WHEN OLD.status LIKE 'PROMPT%' THEN '1B'
 WHEN OLD.status LIKE 'IMAGE%' THEN '2' WHEN OLD.status LIKE 'VIDEO_REVIEW%' OR OLD.status LIKE 'AUDIO%' THEN '4'
 WHEN OLD.status LIKE 'VIDEO%' THEN '3' ELSE '5' END,'状态变更','event',json_object('from',OLD.status,'to',NEW.status));
END;
CREATE TRIGGER qc_audit AFTER INSERT ON qc_reviews BEGIN
 INSERT INTO step_logs(shot_id,stage,action,status,detail_json)
 SELECT shot,'2',NEW.step,'review',json_object('round',NEW.round,'result',json(NEW.result)) FROM image_runs WHERE id=NEW.run;
END;
CREATE TRIGGER check_audit AFTER INSERT ON composition_checks BEGIN
 INSERT INTO step_logs(shot_id,stage,action,status,detail_json,error_message)
 SELECT shot,'5','FFmpeg 硬检',CASE WHEN json_array_length(NEW.report,'$.errors')>0 THEN 'error' ELSE 'done' END,
 json_object('attempt',NEW.attempt,'report',json(NEW.report)),
 CASE WHEN json_array_length(NEW.report,'$.errors')>0 THEN json_extract(NEW.report,'$.errors') END
 FROM compositions WHERE id=NEW.composition AND shot IS NOT NULL;
END;
CREATE TRIGGER render_audit AFTER UPDATE OF phase ON renders WHEN OLD.phase!=NEW.phase BEGIN
 INSERT INTO step_logs(shot_id,stage,action,provider,status,detail_json,error_message)
 SELECT j.shot_id,cast(j.stage AS TEXT),'视频 API · '||NEW.phase,coalesce(n.name,'视频 API'),
 CASE WHEN NEW.phase IN ('failed','stalled','unknown') THEN 'error' ELSE NEW.phase END,
 json_object('job',j.id,'retry',j.retries,'progress',NEW.progress,'elapsed_s',max(0,NEW.changed-OLD.changed)),
 CASE WHEN NEW.phase IN ('failed','stalled','unknown') THEN coalesce(NEW.progress,NEW.phase) END
 FROM jobs j LEFT JOIN generation_routes g ON g.id=NEW.route_id LEFT JOIN compute_nodes n ON n.id=g.node_id
 WHERE j.id=NEW.job_id AND j.shot_id IS NOT NULL;
END;
CREATE TRIGGER audio_audit AFTER INSERT ON audition_events BEGIN
 INSERT INTO step_logs(shot_id,stage,action,status,detail_json)
 SELECT shot,'4',NEW.phase,'review',json_object('revision',NEW.revision,'result',json(NEW.result)) FROM auditions WHERE id=NEW.audition;
END;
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
 AND v.asset IS NULL AND (j.manual=1 OR EXISTS(
   SELECT 1 FROM system_settings WHERE key='auto_start_video' AND value=1))
 AND NOT EXISTS(SELECT 1 FROM jobs WHERE stage IN (1,2) AND state NOT IN ('cancelled','done'))
 AND NOT EXISTS(SELECT 1 FROM direction d JOIN episodes e ON d.episode=e.id JOIN projects p ON p.id=e.project_id WHERE p.deleted_at IS NULL AND d.state!='approved')
 AND NOT EXISTS(SELECT 1 FROM shots WHERE project_id NOT IN (SELECT id FROM projects WHERE deleted_at IS NOT NULL) AND (status GLOB 'STORYBOARD_*'
   OR status GLOB 'PROMPT_*' OR status GLOB 'IMAGE_*'));
PRAGMA user_version=13;
