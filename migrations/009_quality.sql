-- Preserve ids and existing render bindings during the policy CHECK expansion.
CREATE TEMP TABLE saved_routes AS SELECT * FROM generation_routes;
CREATE TEMP TABLE saved_links AS SELECT job_id,route_id FROM renders WHERE route_id IS NOT NULL;
CREATE TEMP TABLE saved_modes AS SELECT * FROM generation_policy;
CREATE TEMP TABLE saved_tools AS SELECT * FROM tool_runs;
DELETE FROM tool_runs;
DELETE FROM generation_routes;
DROP TRIGGER primary_ip_insert;
DROP TABLE generation_policy;
CREATE TABLE generation_policy (
 kind TEXT PRIMARY KEY CHECK(kind IN ('storyboard','prompt','image','video','inpaint','tts','vision','repair')),
 mode TEXT NOT NULL CHECK(mode IN ('local_only','api_only','local_first','api_first','custom'))
) STRICT;
INSERT INTO generation_policy SELECT * FROM saved_modes;
INSERT INTO generation_policy VALUES ('vision','local_first'),('repair','local_first');
INSERT INTO generation_routes SELECT * FROM saved_routes;
UPDATE renders SET route_id=(SELECT route_id FROM saved_links WHERE saved_links.job_id=renders.job_id)
 WHERE job_id IN (SELECT job_id FROM saved_links);
INSERT INTO tool_runs SELECT * FROM saved_tools;
DROP TABLE saved_tools;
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


CREATE TABLE image_runs (
 id INTEGER PRIMARY KEY,
 shot INTEGER NOT NULL REFERENCES shots,
 revision INTEGER NOT NULL DEFAULT 0,
 phase TEXT NOT NULL CHECK(phase IN ('generate','compare','check','repair','camera','prompt','passed','review')),
 round INTEGER NOT NULL CHECK(round BETWEEN 1 AND 100),
 ceiling INTEGER NOT NULL CHECK(ceiling BETWEEN 2 AND 100),
 best INTEGER REFERENCES asset_versions,
 data TEXT NOT NULL CHECK(json_valid(data)),
 updated_at INTEGER NOT NULL DEFAULT (unixepoch())
) STRICT;
CREATE UNIQUE INDEX one_image_run ON image_runs(shot) WHERE phase NOT IN ('passed','review');
CREATE TABLE qc_reviews (
 run INTEGER NOT NULL REFERENCES image_runs,
 revision INTEGER NOT NULL, round INTEGER NOT NULL, step TEXT NOT NULL,
 inputs TEXT NOT NULL CHECK(json_valid(inputs)), result TEXT NOT NULL CHECK(json_valid(result)),
 created_at INTEGER NOT NULL DEFAULT(unixepoch()),
 PRIMARY KEY(run,revision)
) STRICT;
ALTER TABLE generation_routes ADD COLUMN cooldown_until INTEGER NOT NULL DEFAULT 0;
PRAGMA user_version=9;
