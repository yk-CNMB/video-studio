CREATE TABLE direction (
 id INTEGER PRIMARY KEY,
 episode TEXT NOT NULL REFERENCES episodes(id),
 part INTEGER NOT NULL CHECK(part>0),
 excerpt TEXT NOT NULL,
 cast_json TEXT NOT NULL CHECK(json_valid(cast_json)),
 preset TEXT, preset_revision INTEGER,
 context_json TEXT CHECK(json_valid(context_json)),
 first_no INTEGER,
 version INTEGER NOT NULL DEFAULT 1,
 attempts INTEGER NOT NULL DEFAULT 0,
 feedback TEXT NOT NULL DEFAULT '',
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','approval','approved','review')),
 UNIQUE(episode,part),
 FOREIGN KEY(preset,preset_revision) REFERENCES director_presets(name,revision)
) STRICT;
CREATE TABLE direction_versions (
 segment INTEGER NOT NULL REFERENCES direction,
 version INTEGER NOT NULL,
 board TEXT NOT NULL CHECK(json_valid(board)),
 feedback TEXT NOT NULL,
 PRIMARY KEY(segment,version)
) STRICT;
CREATE TABLE prompt_tasks (
 shot INTEGER PRIMARY KEY REFERENCES shots,
 segment INTEGER NOT NULL REFERENCES direction,
 snapshot_revision INTEGER NOT NULL,
 version INTEGER NOT NULL DEFAULT 1,
 feedback TEXT NOT NULL DEFAULT '',
 FOREIGN KEY(shot,snapshot_revision) REFERENCES shot_snapshots(shot_id,revision)
) STRICT;
CREATE INDEX prompt_segment ON prompt_tasks(segment,shot);
CREATE TABLE prompt_versions (
 shot INTEGER NOT NULL REFERENCES prompt_tasks,
 version INTEGER NOT NULL,
 content TEXT NOT NULL CHECK(json_valid(content)),
 feedback TEXT NOT NULL,
 PRIMARY KEY(shot,version)
) STRICT;
PRAGMA user_version=8;
