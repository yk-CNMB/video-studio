"""Durable queue. M2 jobs simulate stages, never call a renderer."""
from uuid import uuid4

from db import connect


def event(db, job, detail):
    db.execute("INSERT INTO job_events(job_id,state,detail) SELECT id,state,? FROM jobs WHERE id=?",
               (detail, job))


def enqueue(path, key, stage, priority=100):
    with connect(path) as db:
        row = db.execute("""INSERT INTO jobs(task_key,stage,priority) VALUES (?,?,?)
                         ON CONFLICT(task_key) DO NOTHING RETURNING id""", (key, stage, priority)).fetchone()
        if row:
            event(db, row[0], "queued")
            return row[0]
        old = db.execute("SELECT id,stage,priority FROM jobs WHERE task_key=?", (key,)).fetchone()
        if tuple(old)[1:] != (stage, priority):
            raise ValueError("key conflict")
        return old[0]


def recover(path):
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        expired = db.execute("SELECT id FROM jobs WHERE state='running' AND expires<=unixepoch()").fetchall()
        for (job,) in expired:
            db.execute("""UPDATE remote_jobs SET phase='unknown'
                          WHERE job_id=? AND phase='submitting'""", (job,))
            db.execute("""UPDATE jobs SET token=NULL,expires=NULL,state=CASE WHEN EXISTS(
                SELECT 1 FROM remote_jobs WHERE job_id=? AND phase!='verified')
                THEN 'unknown' ELSE 'pending' END WHERE id=?""", (job, job))
            event(db, job, "lease expired")
        return len(expired)


def claim(path, media_ready=False, gpu=False):
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""
            UPDATE jobs SET state='running',token=?,expires=unixepoch()+60
            WHERE id=(SELECT id FROM jobs WHERE state='pending' AND shot_id IS NULL
              AND next_at<=unixepoch()
              AND NOT EXISTS(SELECT 1 FROM remote_jobs r WHERE r.job_id=jobs.id)
              AND (stage=1 OR ?)
              AND (stage!=3 OR (? AND (manual=1 OR EXISTS(
                  SELECT 1 FROM system_settings WHERE key='auto_start_video' AND value=1))
                AND NOT EXISTS(SELECT 1 FROM jobs WHERE stage IN (1,2)
                    AND state NOT IN ('done','cancelled'))
                AND NOT EXISTS(SELECT 1 FROM direction WHERE state!='approved')
                AND NOT EXISTS(SELECT 1 FROM shots WHERE status GLOB 'STORYBOARD_*'
                    OR status GLOB 'PROMPT_*' OR status GLOB 'IMAGE_*')))
              ORDER BY CASE WHEN stage IN (1,2) THEN 0 WHEN stage=3 THEN 2 ELSE 1 END,
                       priority,id LIMIT 1)
            RETURNING *""", (uuid4().hex, media_ready, gpu)).fetchone()
        if row:
            event(db, row["id"], "claimed")
            return dict(row)


def lease(db, job):
    db.execute("BEGIN IMMEDIATE")
    if not db.execute("""UPDATE jobs SET expires=unixepoch()+60
                         WHERE id=? AND token=? AND expires>unixepoch()""",
                      (job["id"], job["token"])).rowcount:
        raise ValueError("lost lease")


def checkpoint(path, job, phase=None, remote_id=None):
    with connect(path) as db:
        lease(db, job)
        if phase is None:
            return
        if phase == "submitting":
            db.execute("INSERT INTO remote_jobs(job_id,request_key,phase) VALUES (?,?,?)",
                       (job["id"], uuid4().hex, phase))
        elif phase == "submitted" and remote_id:
            if not db.execute("""UPDATE remote_jobs SET phase=?,remote_id=?
                WHERE job_id=? AND phase='submitting'""", (phase, remote_id, job["id"])).rowcount:
                raise ValueError("unexpected submission")
        else:
            raise ValueError("invalid phase")
        event(db, job["id"], phase)
        return db.execute("SELECT request_key FROM remote_jobs WHERE job_id=?", (job["id"],)).fetchone()[0]


def finish(path, job, retry=False, delay=0):
    with connect(path) as db:
        lease(db, job)
        jid = job["id"]
        remote = db.execute("SELECT phase FROM remote_jobs WHERE job_id=?", (jid,)).fetchone()
        state = "done"
        if remote and remote[0] != "verified":
            state = "unknown"
            db.execute("UPDATE remote_jobs SET phase='unknown' WHERE job_id=? AND phase='submitting'", (jid,))
        elif retry:
            state = "pending" if job["retries"] < 5 else "failed"
            delay = max(delay, 10 * 2 ** min(job["retries"], 5))
        db.execute("""UPDATE jobs SET state=?,token=NULL,expires=NULL,retries=retries+?,
                      next_at=unixepoch()+? WHERE id=?""", (state, int(retry), delay, jid))
        event(db, jid, "retry" if retry else "finished or awaiting reconciliation")


def action(path, jid, command):
    transitions = {"pause": ("pending", "paused"), "resume": ("paused", "pending"),
                   "retry": ("failed", "pending"), "cancel": ("pending","cancelled")}
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()
        if not row:
            raise KeyError(jid)
        if command == "retry" and db.execute("SELECT 1 FROM remote_jobs WHERE job_id=?", (jid,)).fetchone():
            raise ValueError("use a new reviewed submission key")
        old, new = transitions[command]
        if row[0] != old and not (command == "cancel" and row[0] == "paused"):
            raise ValueError("unsafe transition")
        db.execute("UPDATE jobs SET state=?,retries=CASE WHEN ? THEN 0 ELSE retries END WHERE id=?",
                   (new, command == "retry", jid))
        event(db, jid, command)


def start_batch(path):
    with connect(path) as db:
        ids = db.execute("""UPDATE jobs SET manual=1 WHERE stage=3 AND state='pending'
                            AND manual=0 RETURNING id""").fetchall()
        for (jid,) in ids:
            event(db, jid, "manual batch")
        return len(ids)
