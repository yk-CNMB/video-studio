-- Preserve ids and existing render bindings during the policy CHECK expansion.
CREATE TEMP TABLE saved_routes AS SELECT * FROM generation_routes;
CREATE TEMP TABLE saved_links AS SELECT job_id,route_id FROM renders WHERE route_id IS NOT NULL;
CREATE TEMP TABLE saved_modes AS SELECT * FROM generation_policy;
DELETE FROM generation_routes;
DROP TRIGGER primary_ip_insert;
DROP TABLE generation_policy;
CREATE TABLE generation_policy (
 kind TEXT PRIMARY KEY CHECK(kind IN ('storyboard','prompt','image','video','inpaint','tts')),
 mode TEXT NOT NULL CHECK(mode IN ('local_only','api_only','local_first','api_first','custom'))
) STRICT;
INSERT INTO generation_policy SELECT * FROM saved_modes;
INSERT INTO generation_policy VALUES ('storyboard','api_first'),('prompt','api_first'),('tts','local_first');
INSERT INTO generation_routes SELECT * FROM saved_routes;
UPDATE renders SET route_id=(SELECT route_id FROM saved_links WHERE saved_links.job_id=renders.job_id)
 WHERE job_id IN (SELECT job_id FROM saved_links);
DROP TABLE saved_modes;
DROP TABLE saved_links;
DROP TABLE saved_routes;
CREATE TRIGGER primary_ip_insert AFTER INSERT ON system_settings WHEN NEW.key='comfyui_ip'
BEGIN
 INSERT INTO compute_nodes(name,address,port)
 VALUES('ComfyUI',NEW.value,coalesce((SELECT value FROM system_settings WHERE key='comfyui_port'),8188))
 ON CONFLICT(name) DO UPDATE SET address=excluded.address,enabled=1;
 INSERT OR IGNORE INTO generation_routes(kind,node_id,priority)
 SELECT kind,id,100 FROM generation_policy CROSS JOIN compute_nodes
 WHERE kind IN ('image','video') AND name='ComfyUI';
END;

DROP INDEX render_single;
CREATE UNIQUE INDEX render_per_host ON renders(endpoint)
 WHERE phase IN ('submitting','unknown','running','stalled','downloading');
ALTER TABLE renders ADD COLUMN bound_node INTEGER REFERENCES compute_nodes;
CREATE TABLE director_presets (
 name TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
 profile TEXT NOT NULL CHECK(json_valid(profile) AND json_type(profile)='object'),
 PRIMARY KEY(name,revision)
) STRICT;
CREATE TABLE tool_runs (
 id INTEGER PRIMARY KEY, task_key TEXT NOT NULL, kind TEXT NOT NULL REFERENCES generation_policy,
 source TEXT NOT NULL, route INTEGER NOT NULL, input_hash TEXT NOT NULL,
 preset_name TEXT, preset_revision INTEGER,
 state TEXT NOT NULL CHECK(state IN ('submitting','submitted','unknown')),
 receipt TEXT, created_at INTEGER NOT NULL DEFAULT(unixepoch()),
 UNIQUE(kind,task_key),
 FOREIGN KEY(preset_name,preset_revision) REFERENCES director_presets(name,revision)
) STRICT;
PRAGMA user_version=7;
