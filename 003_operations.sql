CREATE TABLE worker_heartbeat (
 worker TEXT PRIMARY KEY, pid INTEGER NOT NULL, last_seen INTEGER NOT NULL
) STRICT;
CREATE TABLE api_usage (
 request_id TEXT PRIMARY KEY, provider_id INTEGER NOT NULL,
 started_at INTEGER NOT NULL DEFAULT (unixepoch()),
 state TEXT NOT NULL DEFAULT 'reserved' CHECK(state IN ('reserved','completed','uncertain')),
 tokens INTEGER CHECK(tokens>=0), cost_micros INTEGER CHECK(cost_micros>=0)
) STRICT;
CREATE INDEX usage_daily ON api_usage(provider_id,started_at);
ALTER TABLE api_providers ADD COLUMN daily_calls INTEGER CHECK(daily_calls>=0);
PRAGMA user_version=3;
