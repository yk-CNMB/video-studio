from db import connect
from jobs import event


def reconcile(path, request_key, remote_id, verified=False):
    """Use only with evidence from the adapter. Never requeue unknown submissions."""
    if not remote_id:
        raise ValueError("remote id required")
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT job_id FROM remote_jobs r JOIN jobs j ON j.id=r.job_id
            WHERE request_key=? AND j.state='unknown' AND (remote_id IS NULL OR remote_id=?)
            AND NOT EXISTS(SELECT 1 FROM renders WHERE job_id=j.id)""",
                         (request_key, remote_id)).fetchone()
        if not row:
            raise ValueError("unmatched evidence")
        db.execute("UPDATE remote_jobs SET remote_id=?,phase=? WHERE request_key=?",
                   (remote_id, "verified" if verified else "submitted", request_key))
        if verified:
            db.execute("UPDATE jobs SET state='done' WHERE id=?", (row[0],))
        event(db, row[0], "artifact verified" if verified else "remote located")


def reserve(path, provider, request):
    import steps
    shot,stage=steps.scope.get() or (None,None)
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        return bool(db.execute("""INSERT INTO api_usage(request_id,provider_id,shot,stage)
            SELECT ?,id,?,? FROM api_providers p WHERE id=? AND enabled=1
            AND (SELECT daily_calls=0 OR daily_calls>(SELECT count(*) FROM api_usage
                 WHERE started_at>=unixepoch('now','start of day')) FROM production_limits)
            AND cooldown_until<=unixepoch() AND (daily_calls IS NULL OR daily_calls>(
             SELECT count(*) FROM api_usage WHERE provider_id=p.id
             AND started_at>=unixepoch('now','start of day')))
            ON CONFLICT(request_id) DO NOTHING""", (request,shot,stage,provider)).rowcount)


def record(path, request, tokens=None, cost=None, uncertain=False):
    with connect(path) as db:
        if not db.execute("""UPDATE api_usage SET state=?,tokens=?,cost_micros=?
            WHERE request_id=? AND state='reserved'""",
            ("uncertain" if uncertain else "completed", tokens, cost, request)).rowcount:
            raise ValueError("unknown or settled request")


def daily(path):
    with connect(path) as db:
        return [dict(row) for row in db.execute("""SELECT provider_id,count(*) calls,
            sum(tokens) tokens,sum(cost_micros) cost_micros,count(*)-count(cost_micros) unpriced
            FROM api_usage WHERE started_at>=unixepoch('now','start of day') GROUP BY provider_id""")]
