CREATE TABLE projects (
 id INTEGER PRIMARY KEY, title TEXT NOT NULL CHECK(length(trim(title))>0),
 style TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL DEFAULT (unixepoch())
) STRICT;
CREATE TABLE episodes (
 id TEXT PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects,
 seq INTEGER NOT NULL CHECK(seq>0), title TEXT NOT NULL, body TEXT NOT NULL,
 summary TEXT NOT NULL DEFAULT '', UNIQUE(project_id,seq), UNIQUE(project_id,id)
) STRICT;
ALTER TABLE shots ADD COLUMN story_episode TEXT REFERENCES episodes(id);
ALTER TABLE shots ADD COLUMN needs_review INTEGER NOT NULL DEFAULT 0 CHECK(needs_review IN (0,1));
ALTER TABLE director_rulebook ADD COLUMN project_id INTEGER REFERENCES projects;
ALTER TABLE director_rulebook ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE world_bible RENAME TO legacy_entities;
CREATE TABLE world_bible (
 id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects,
 entity_name TEXT NOT NULL, entity_type TEXT NOT NULL,
 reference_image_path TEXT, physical_state TEXT NOT NULL DEFAULT '',
 updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
 UNIQUE(project_id,entity_name,entity_type), UNIQUE(project_id,id)
) STRICT;
INSERT INTO world_bible(id,entity_name,entity_type,reference_image_path,physical_state,updated_at)
 SELECT id,entity_name,entity_type,reference_image_path,physical_state,updated_at FROM legacy_entities;
DROP TABLE legacy_entities;
CREATE UNIQUE INDEX legacy_name ON world_bible(entity_name,entity_type) WHERE project_id IS NULL;
CREATE TABLE entity_references (
 id INTEGER PRIMARY KEY, entity_id INTEGER NOT NULL REFERENCES world_bible,
 filename TEXT NOT NULL, sha256 TEXT NOT NULL, purpose TEXT NOT NULL,
 weight REAL NOT NULL CHECK(weight BETWEEN 0 AND 2), UNIQUE(entity_id,sha256,purpose)
) STRICT;
CREATE TABLE entity_state_history (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, entity_id INTEGER NOT NULL,
 episode_id TEXT NOT NULL, shot_no INTEGER NOT NULL CHECK(shot_no>=0),
 description TEXT NOT NULL, created_at INTEGER NOT NULL DEFAULT (unixepoch()),
 FOREIGN KEY(project_id,entity_id) REFERENCES world_bible(project_id,id),
 FOREIGN KEY(project_id,episode_id) REFERENCES episodes(project_id,id)
) STRICT;
CREATE INDEX state_lookup ON entity_state_history(entity_id,episode_id,shot_no,id);
CREATE TABLE shot_snapshots (
 shot_id INTEGER NOT NULL REFERENCES shots, revision INTEGER NOT NULL,
 payload TEXT NOT NULL CHECK(json_valid(payload)), PRIMARY KEY(shot_id,revision)
) STRICT;
PRAGMA user_version=4;
