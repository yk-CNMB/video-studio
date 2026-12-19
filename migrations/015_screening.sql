ALTER TABLE feedback_turns RENAME TO previous_turns;
CREATE TABLE feedback_turns(
 id INTEGER PRIMARY KEY,
 shot_id INTEGER NOT NULL REFERENCES shots,
 stage TEXT NOT NULL CHECK(stage IN ('1A','2','3','4','5')),
 revision INTEGER NOT NULL,
 message TEXT NOT NULL,
 plan TEXT NOT NULL CHECK(json_valid(plan)),
 fingerprint TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('draft','superseded','cancelled','queued','executed','failed')),
 applied TEXT CHECK(json_valid(applied)),
 result TEXT,
 created_at INTEGER NOT NULL DEFAULT(unixepoch())
) STRICT;
INSERT INTO feedback_turns SELECT * FROM previous_turns;
DROP TABLE previous_turns;
CREATE UNIQUE INDEX feedback_open ON feedback_turns(shot_id,stage) WHERE state='draft';
CREATE INDEX feedback_history ON feedback_turns(shot_id,stage,id DESC);
PRAGMA user_version=15;
