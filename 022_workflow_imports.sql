CREATE TABLE workflow_imports(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 name TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('image','video')),
 graph TEXT NOT NULL CHECK(json_valid(graph)),
 mapping TEXT NOT NULL CHECK(json_valid(mapping)),
 output TEXT NOT NULL, slots INTEGER NOT NULL CHECK(slots>=0)
) STRICT;
PRAGMA user_version=22;
