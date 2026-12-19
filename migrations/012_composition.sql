CREATE TABLE compositions (
 id INTEGER PRIMARY KEY,
 episode TEXT NOT NULL REFERENCES episodes,
 shot INTEGER REFERENCES shots,
 revision INTEGER NOT NULL,
 recipe TEXT NOT NULL CHECK(json_valid(recipe)),
 state TEXT NOT NULL CHECK(state IN ('pending','passed','hold')),
 ceiling INTEGER NOT NULL CHECK(ceiling BETWEEN 2 AND 100),
 filename TEXT UNIQUE, digest TEXT, duration_ms INTEGER,
 final_asset INTEGER REFERENCES asset_versions,
 confirmed_at INTEGER, created_at INTEGER NOT NULL DEFAULT (unixepoch())
) STRICT;
CREATE UNIQUE INDEX composition_version ON compositions(episode,coalesce(shot,-1),revision);
CREATE UNIQUE INDEX episode_confirmed ON compositions(episode) WHERE confirmed_at IS NOT NULL AND shot IS NULL;
CREATE TABLE composition_checks (
 composition INTEGER NOT NULL REFERENCES compositions,
 attempt INTEGER NOT NULL, report TEXT NOT NULL CHECK(json_valid(report)),
 PRIMARY KEY(composition,attempt)
) STRICT;
CREATE TABLE feedback (
 id INTEGER PRIMARY KEY, composition INTEGER NOT NULL REFERENCES compositions,
 category TEXT NOT NULL CHECK(category IN ('visual','audio')),
 comment TEXT NOT NULL CHECK(length(trim(comment))>0),
 rule INTEGER UNIQUE REFERENCES director_rulebook,
 created_at INTEGER NOT NULL DEFAULT (unixepoch())
) STRICT;
PRAGMA user_version=12;
