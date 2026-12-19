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
 kind TEXT PRIMARY KEY CHECK(kind IN ('storyboard','prompt','image','video','inpaint','tts','vision','repair','listening')),
 mode TEXT NOT NULL CHECK(mode IN ('local_only','api_only','local_first','api_first','custom'))
) STRICT;
INSERT INTO generation_policy SELECT * FROM saved_modes;
INSERT INTO generation_policy VALUES ('listening','local_first');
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



CREATE TABLE voice_bindings (
 entity INTEGER PRIMARY KEY REFERENCES world_bible,
 voice TEXT NOT NULL CHECK(length(trim(voice))>0)
) STRICT;
CREATE TABLE auditions (
 id INTEGER PRIMARY KEY,shot INTEGER NOT NULL REFERENCES shots,
 batch INTEGER REFERENCES video_batches,phase TEXT NOT NULL CHECK(phase IN
 ('proxy','review','voice','speak','listen','ready','hold')),
 revision INTEGER NOT NULL DEFAULT 0,ceiling INTEGER NOT NULL CHECK(ceiling BETWEEN 2 AND 100),
 main_video INTEGER REFERENCES asset_versions, data TEXT NOT NULL CHECK(json_valid(data)),
 updated_at INTEGER NOT NULL DEFAULT(unixepoch())
) STRICT;
CREATE UNIQUE INDEX one_audition ON auditions(shot);
CREATE TABLE dialogue_segments (
 audition INTEGER NOT NULL REFERENCES auditions,video INTEGER NOT NULL REFERENCES asset_versions,
 ordinal INTEGER NOT NULL, speaker INTEGER NOT NULL REFERENCES world_bible,
 text TEXT NOT NULL,emotion TEXT NOT NULL,start_ms INTEGER NOT NULL CHECK(start_ms>=0),
 end_ms INTEGER NOT NULL CHECK(end_ms>start_ms),PRIMARY KEY(audition,video,ordinal)
) STRICT;
CREATE TABLE audio_clips (
 audition INTEGER NOT NULL REFERENCES auditions,label TEXT NOT NULL CHECK(label IN ('A1','A2','A3')),
 round INTEGER NOT NULL, ordinal INTEGER NOT NULL,filename TEXT NOT NULL,
 duration_ms INTEGER NOT NULL CHECK(duration_ms>0),voice TEXT NOT NULL,
 PRIMARY KEY(audition,label,round,ordinal)
) STRICT;
CREATE TABLE audition_events (
 audition INTEGER NOT NULL REFERENCES auditions,revision INTEGER NOT NULL,
 phase TEXT NOT NULL,result TEXT NOT NULL CHECK(json_valid(result)),
 PRIMARY KEY(audition,revision)
) STRICT;
PRAGMA user_version=11;
