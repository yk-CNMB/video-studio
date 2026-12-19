CREATE TABLE automation(
 shot INTEGER PRIMARY KEY REFERENCES shots(id) ON DELETE CASCADE,
 mode INTEGER NOT NULL CHECK(mode IN (0,1,2)), -- paused, continuous, one render batch
 version INTEGER NOT NULL DEFAULT 1,
 note TEXT NOT NULL DEFAULT '',
 due INTEGER NOT NULL DEFAULT 0
) STRICT;
CREATE INDEX automation_due ON automation(due) WHERE mode>0;
PRAGMA user_version=16;
