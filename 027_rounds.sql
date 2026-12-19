DROP TRIGGER qc_audit;
CREATE TEMP TABLE saved_reviews AS SELECT * FROM qc_reviews;
DELETE FROM qc_reviews;
CREATE TABLE image_runs_new (
 id INTEGER PRIMARY KEY,
 shot INTEGER NOT NULL REFERENCES shots,
 revision INTEGER NOT NULL DEFAULT 0,
 phase TEXT NOT NULL CHECK(phase IN ('generate','compare','check','repair','camera','prompt','passed','review')),
 round INTEGER NOT NULL CHECK(round>=1),
 ceiling INTEGER NOT NULL CHECK(ceiling BETWEEN 2 AND 100),
 best INTEGER REFERENCES asset_versions,
 data TEXT NOT NULL CHECK(json_valid(data)),
 updated_at INTEGER NOT NULL DEFAULT (unixepoch())
) STRICT;
INSERT INTO image_runs_new SELECT * FROM image_runs;
DROP TABLE image_runs;
ALTER TABLE image_runs_new RENAME TO image_runs;
CREATE UNIQUE INDEX one_image_run ON image_runs(shot) WHERE phase NOT IN ('passed','review');
INSERT INTO qc_reviews SELECT * FROM saved_reviews;
DROP TABLE saved_reviews;
CREATE TRIGGER qc_audit AFTER INSERT ON qc_reviews BEGIN
 INSERT INTO step_logs(shot_id,stage,action,status,detail_json)
 SELECT shot,'2',NEW.step,'review',json_object('round',NEW.round,'result',json(NEW.result)) FROM image_runs WHERE id=NEW.run;
END;
PRAGMA user_version=27;
