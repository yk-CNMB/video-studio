CREATE TABLE compute_nodes (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
 address INTEGER NOT NULL CHECK(address BETWEEN 0 AND 4294967295),
 port INTEGER NOT NULL CHECK(port BETWEEN 1 AND 65535),
 enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
 cooldown_until INTEGER NOT NULL DEFAULT 0,
 UNIQUE(address,port)
) STRICT;
CREATE TABLE generation_policy (
 kind TEXT PRIMARY KEY CHECK(kind IN ('image','video','inpaint')),
 mode TEXT NOT NULL CHECK(mode IN ('local_only','api_only','local_first','api_first','custom'))
) STRICT;
INSERT INTO generation_policy VALUES ('image','local_first'),('video','local_only'),('inpaint','local_first');
CREATE TABLE generation_routes (
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL REFERENCES generation_policy,
 node_id INTEGER REFERENCES compute_nodes ON DELETE CASCADE,
 provider_id INTEGER REFERENCES api_providers ON DELETE CASCADE,
 priority INTEGER NOT NULL CHECK(priority>=0),
 enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
 CHECK((node_id IS NULL) != (provider_id IS NULL)),
 UNIQUE(kind,node_id), UNIQUE(kind,provider_id)
) STRICT;
INSERT INTO compute_nodes(name,address,port)
 SELECT 'ComfyUI',value,coalesce((SELECT value FROM system_settings WHERE key='comfyui_port'),8188)
 FROM system_settings WHERE key='comfyui_ip';
INSERT INTO generation_routes(kind,node_id,priority)
 SELECT kind,id,100 FROM generation_policy CROSS JOIN compute_nodes WHERE kind!='inpaint';
CREATE TABLE generation_history (
 id INTEGER PRIMARY KEY, task_key TEXT NOT NULL, kind TEXT NOT NULL, source TEXT NOT NULL,
 outcome TEXT NOT NULL, created_at INTEGER NOT NULL DEFAULT(unixepoch())
) STRICT;
CREATE INDEX generation_task ON generation_history(task_key,id);
ALTER TABLE renders ADD COLUMN route_id INTEGER REFERENCES generation_routes ON DELETE SET NULL;
-- Preserve the M1 settings interface for the default node only.
CREATE TRIGGER primary_ip_insert AFTER INSERT ON system_settings WHEN NEW.key='comfyui_ip'
BEGIN
 INSERT INTO compute_nodes(name,address,port)
 VALUES('ComfyUI',NEW.value,coalesce((SELECT value FROM system_settings WHERE key='comfyui_port'),8188))
 ON CONFLICT(name) DO UPDATE SET address=excluded.address,enabled=1;
 INSERT OR IGNORE INTO generation_routes(kind,node_id,priority)
 SELECT kind,id,100 FROM generation_policy CROSS JOIN compute_nodes
 WHERE kind!='inpaint' AND name='ComfyUI';
END;
CREATE TRIGGER primary_change AFTER UPDATE OF value ON system_settings
 WHEN NEW.key IN ('comfyui_ip','comfyui_port')
BEGIN
 UPDATE compute_nodes SET address=CASE WHEN NEW.key='comfyui_ip' THEN NEW.value ELSE address END,
 port=CASE WHEN NEW.key='comfyui_port' THEN NEW.value ELSE port END WHERE name='ComfyUI';
END;
CREATE TRIGGER primary_port_insert AFTER INSERT ON system_settings WHEN NEW.key='comfyui_port'
BEGIN
 UPDATE compute_nodes SET port=NEW.value WHERE name='ComfyUI';
END;
CREATE TRIGGER primary_delete AFTER DELETE ON system_settings
 WHEN OLD.key IN ('comfyui_ip','comfyui_port')
BEGIN
 UPDATE compute_nodes SET enabled=CASE WHEN OLD.key='comfyui_ip' THEN 0 ELSE enabled END,
 port=CASE WHEN OLD.key='comfyui_port' THEN 8188 ELSE port END WHERE name='ComfyUI';
END;
PRAGMA user_version=6;
