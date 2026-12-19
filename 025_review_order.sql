-- Preserve the effective pre-upgrade order independently per review list.
ALTER TABLE review_routes ADD COLUMN position INTEGER NOT NULL DEFAULT 0 CHECK(position >= 0);
WITH ranked AS (
 SELECT r.rowid rid,row_number() OVER (
   PARTITION BY r.stage,r.purpose ORDER BY p.priority,p.id
 )-1 pos FROM review_routes r JOIN api_providers p ON p.id=r.provider
)
UPDATE review_routes SET position=(SELECT pos FROM ranked WHERE rid=review_routes.rowid);
CREATE UNIQUE INDEX review_position ON review_routes(stage,purpose,position);
PRAGMA user_version=25;
