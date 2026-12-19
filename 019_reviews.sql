ALTER TABLE feedback_turns ADD COLUMN sample INTEGER NOT NULL DEFAULT 0 CHECK(sample>=0);
DROP INDEX feedback_open;
DROP INDEX feedback_history;
CREATE UNIQUE INDEX feedback_open ON feedback_turns(shot_id,stage,sample) WHERE state='draft';
CREATE INDEX feedback_history ON feedback_turns(shot_id,stage,sample,id DESC);
CREATE TABLE review_modes(
 stage TEXT PRIMARY KEY CHECK(stage IN ('1A','2','3','4','5')),
 shared INTEGER NOT NULL CHECK(shared IN(0,1)),
 mode TEXT NOT NULL CHECK(mode IN('frames','full','hybrid'))
) STRICT;
CREATE TABLE review_routes(
 stage TEXT NOT NULL REFERENCES review_modes(stage) ON DELETE CASCADE,
 purpose TEXT NOT NULL CHECK(purpose IN ('auto','chat')),
 provider INTEGER NOT NULL REFERENCES api_providers(id) ON DELETE RESTRICT,
 PRIMARY KEY(stage,purpose,provider)
) STRICT;
CREATE TABLE review_reports(
 shot INTEGER NOT NULL REFERENCES shots(id),stage TEXT NOT NULL,
 sample INTEGER NOT NULL,report TEXT NOT NULL CHECK(json_valid(report)),
 created_at INTEGER NOT NULL DEFAULT(unixepoch()),
 PRIMARY KEY(shot,stage,sample)
) STRICT;
PRAGMA user_version=19;
