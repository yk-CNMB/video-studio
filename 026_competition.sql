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
 AND a.is_final_selected=1 AND ((a.hard_check_passed=1)
 OR (s.entry_stage='3' AND s.input_type='image' AND a.file_path=s.input_source)) AND a.cleanup_status='kept'
 AND j.state='pending' AND j.stage=3 AND j.shot_id=s.id AND j.next_at<=unixepoch()
 AND v.asset IS NULL AND j.id IN (SELECT job FROM allowed_video)
 AND s.id NOT IN (SELECT id FROM blocked_video);
PRAGMA user_version=26;
