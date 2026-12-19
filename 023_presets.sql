CREATE TABLE api_presets (
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL COLLATE NOCASE,
 model TEXT NOT NULL, native INTEGER NOT NULL DEFAULT 0
) STRICT;
ALTER TABLE api_providers ADD COLUMN preset_id INTEGER REFERENCES api_presets(id) ON DELETE CASCADE;
CREATE INDEX provider_preset ON api_providers(preset_id,stage);
ALTER TABLE renders ADD COLUMN image_kind TEXT NOT NULL DEFAULT 'image' CHECK(image_kind IN ('image','inpaint'));
UPDATE renders SET image_kind='inpaint' WHERE job_id IN
 (SELECT j.id FROM jobs j JOIN tool_runs t USING(task_key) WHERE t.kind='inpaint');

CREATE TEMP TABLE saved_patterns AS SELECT * FROM model_prompts;
DROP TABLE model_prompts;
ALTER TABLE workflows RENAME TO old_workflows;
CREATE TABLE workflows(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('image','inpaint','video')),
 node INTEGER NOT NULL REFERENCES compute_nodes(id), graph TEXT NOT NULL CHECK(json_valid(graph)),
 mapping TEXT NOT NULL CHECK(json_valid(mapping)), output TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 0
) STRICT;
INSERT INTO workflows SELECT * FROM old_workflows;
DROP TABLE old_workflows;
CREATE UNIQUE INDEX workflow_active ON workflows(kind,node) WHERE active=1;
CREATE TABLE model_prompts(
 workflow INTEGER PRIMARY KEY REFERENCES workflows(id) ON DELETE CASCADE,
 model TEXT NOT NULL, pattern TEXT NOT NULL
) STRICT;
INSERT INTO model_prompts SELECT * FROM saved_patterns;
DROP TABLE saved_patterns;
ALTER TABLE workflow_imports RENAME TO old_imports;
CREATE TABLE workflow_imports(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('image','inpaint','video')),
 graph TEXT NOT NULL CHECK(json_valid(graph)),mapping TEXT NOT NULL CHECK(json_valid(mapping)),
 output TEXT NOT NULL,slots INTEGER NOT NULL CHECK(slots>=0)
) STRICT;
INSERT INTO workflow_imports SELECT * FROM old_imports;
DROP TABLE old_imports;
PRAGMA user_version=23;
