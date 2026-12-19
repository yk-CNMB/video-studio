ALTER TABLE projects ADD COLUMN description TEXT NOT NULL DEFAULT '';
INSERT INTO director_rulebook(project_id,category,rule_text,source_feedback,enabled)
 SELECT p.id,'visual',trim(p.style),'原项目导演风格',1 FROM projects p
 WHERE length(trim(p.style))>0 AND NOT EXISTS(
 SELECT 1 FROM director_rulebook r WHERE r.project_id=p.id AND r.category='visual' AND trim(r.rule_text)=trim(p.style));
UPDATE projects SET style='' WHERE style!='';

ALTER TABLE auditions ADD COLUMN archived INTEGER NOT NULL DEFAULT 0;
DROP INDEX one_audition;
CREATE UNIQUE INDEX one_audition ON auditions(shot) WHERE archived=0;
CREATE TABLE feedback_turns(
 id INTEGER PRIMARY KEY,
 shot_id INTEGER NOT NULL REFERENCES shots,
 stage TEXT NOT NULL CHECK(stage IN ('2','3','4','5')),
 revision INTEGER NOT NULL,
 message TEXT NOT NULL,
 plan TEXT NOT NULL CHECK(json_valid(plan)),
 fingerprint TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('draft','superseded','cancelled','queued','executed','failed')),
 applied TEXT CHECK(json_valid(applied)),
 result TEXT,
 created_at INTEGER NOT NULL DEFAULT(unixepoch())
) STRICT;
CREATE UNIQUE INDEX feedback_open ON feedback_turns(shot_id,stage) WHERE state='draft';
CREATE INDEX feedback_history ON feedback_turns(shot_id,stage,id DESC);
PRAGMA user_version=14;
