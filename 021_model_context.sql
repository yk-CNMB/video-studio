CREATE TABLE model_runs(
 run INTEGER PRIMARY KEY REFERENCES tool_runs(id) ON DELETE CASCADE,
 targets TEXT NOT NULL CHECK(json_valid(targets)),
 applied TEXT CHECK(applied IS NULL OR json_valid(applied))
) STRICT;
CREATE TABLE prompt_sources(
 shot INTEGER NOT NULL REFERENCES shots(id), digest TEXT NOT NULL,
 target TEXT NOT NULL CHECK(json_valid(target)),
 original TEXT NOT NULL CHECK(json_valid(original)),
 PRIMARY KEY(shot,digest)
) STRICT;
PRAGMA user_version=21;
