ALTER TABLE automation ADD COLUMN paused INTEGER NOT NULL DEFAULT 0 CHECK(paused IN (0,1));
UPDATE automation SET paused=1 WHERE mode=0;
CREATE TABLE production_presets(
 id INTEGER PRIMARY KEY,
 name TEXT NOT NULL UNIQUE,
 config TEXT NOT NULL CHECK(json_valid(config))
) STRICT;

-- New interactive shots run continuously unless paused. Preserve the legacy
-- worker gate for tasks that were not submitted through the workbench.
CREATE VIEW allowed_video AS
 SELECT j.id AS job FROM jobs j JOIN shots s ON s.id=j.shot_id
 LEFT JOIN automation a ON a.shot=s.id WHERE j.stage=3 AND
 CASE WHEN a.mode IS NULL THEN j.manual=1 OR EXISTS(
   SELECT 1 FROM system_settings WHERE key='auto_start_video' AND value=1)
 ELSE a.mode>0 AND (j.manual=1 OR (a.mode=1 AND coalesce((
   SELECT json_extract(options,'$.pause_before_video') FROM step_config
   WHERE project_id=s.project_id AND stage='3' AND (shot_id=s.id OR shot_id IS NULL)
   AND json_type(options,'$.pause_before_video') IS NOT NULL
   ORDER BY shot_id DESC LIMIT 1),0)=0)) END;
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
 AND NOT EXISTS(SELECT 1 FROM jobs WHERE stage IN (1,2) AND state NOT IN ('cancelled','done'))
 AND NOT EXISTS(SELECT 1 FROM direction d JOIN episodes e ON d.episode=e.id JOIN projects p ON p.id=e.project_id WHERE p.deleted_at IS NULL AND d.state!='approved')
 AND NOT EXISTS(SELECT 1 FROM shots WHERE project_id NOT IN (SELECT id FROM projects WHERE deleted_at IS NOT NULL) AND (status GLOB 'STORYBOARD_*'
   OR status GLOB 'PROMPT_*' OR status GLOB 'IMAGE_*'));
PRAGMA user_version=17;
