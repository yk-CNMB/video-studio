CREATE TABLE renders (
 job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
 workflow TEXT NOT NULL CHECK(json_valid(workflow)),
 digest TEXT NOT NULL,
 endpoint TEXT,
 output_node TEXT NOT NULL,
 phase TEXT NOT NULL DEFAULT 'queued' CHECK(phase IN
 ('queued','submitting','unknown','running','stalled','downloading','verified','failed')),
 progress TEXT,
 changed INTEGER NOT NULL DEFAULT (unixepoch()),
 filename TEXT, sha256 TEXT, bytes INTEGER,
 UNIQUE(filename)
) STRICT;
CREATE INDEX render_phase ON renders(phase,changed);
CREATE UNIQUE INDEX render_single ON renders((1))
 WHERE phase IN ('submitting','unknown','running','stalled','downloading');
PRAGMA user_version=5;
