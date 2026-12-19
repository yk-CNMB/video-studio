CREATE TABLE model_prompts(
 workflow INTEGER PRIMARY KEY REFERENCES workflows(id) ON DELETE CASCADE,
 model TEXT NOT NULL, pattern TEXT NOT NULL
) STRICT;
CREATE TABLE rendered_prompts(
 job INTEGER PRIMARY KEY REFERENCES jobs(id), model TEXT NOT NULL, positive TEXT NOT NULL
) STRICT;
CREATE TABLE visual_links(
 project INTEGER PRIMARY KEY REFERENCES projects(id),
 mode TEXT NOT NULL CHECK(mode IN ('off','local','all'))
) STRICT;
CREATE TABLE cut_history(
 id INTEGER PRIMARY KEY, episode TEXT NOT NULL REFERENCES episodes(id), operation TEXT NOT NULL,
 before_json TEXT NOT NULL CHECK(json_valid(before_json)), created_at INTEGER NOT NULL DEFAULT(unixepoch())
) STRICT;
ALTER TABLE entity_state_history ADD COLUMN retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1));
CREATE TABLE shot_state_writes(
 shot INTEGER NOT NULL REFERENCES shots(id), entity INTEGER NOT NULL REFERENCES world_bible(id),
 history INTEGER NOT NULL REFERENCES entity_state_history(id), PRIMARY KEY(shot,entity)
) STRICT;
PRAGMA user_version=20;
