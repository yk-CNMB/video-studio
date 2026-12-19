"""One active submission per endpoint. Never replay a possibly accepted POST."""
import hashlib
import seeds
import json
from copy import deepcopy
from uuid import uuid4

from db import connect
from jobs import event


def build(template, mapping, values):
    graph = deepcopy(template)
    if not graph or mapping.keys() != values.keys():
        raise ValueError("incomplete workflow")
    for node in graph.values():
        if not node.get("class_type") or not isinstance(node.get("inputs"), dict):
            raise ValueError("expected exported API-format workflow")
    for key, (node, field) in mapping.items():
        inputs = graph[node]["inputs"]
        if field not in inputs or isinstance(inputs[field], list):
            raise ValueError("missing field or linked socket")
        if type(values[key]) not in (str,int,float,bool):
            raise ValueError("scalar required")
        inputs[field] = seeds.bounded(values[key]) if key=="seed" else values[key]
    return seeds.normalize(graph)


def enqueue(path, key, shot, stage, graph, output, priority=100, *, node=None,image_kind="image"):
    if stage != 2 or output not in graph or shot is None:
        raise ValueError("invalid render")
    data = json.dumps(build(graph,{},{}), sort_keys=True, allow_nan=False)
    digest = hashlib.sha256(data.encode()).hexdigest()
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("""SELECT j.id,shot_id,stage,digest,output_node,bound_node FROM jobs j
            JOIN renders r ON j.id=r.job_id WHERE task_key=?""", (key,)).fetchone()
        if old:
            if tuple(old)[1:] != (shot,stage,digest,output,node):
                raise ValueError("task key reused")
            return old[0]
        jid = db.execute("INSERT INTO jobs(task_key,shot_id,stage,priority) VALUES(?,?,?,?)",
                         (key,shot,stage,priority)).lastrowid
        db.execute("INSERT INTO renders(job_id,workflow,digest,output_node,bound_node,image_kind) VALUES(?,?,?,?,?,?)",
                   (jid,data,digest,output,node,image_kind))
        event(db,jid,"render queued")
        return jid


def current(db, endpoint):
    row = db.execute("""SELECT r.*,m.request_key,m.remote_id,j.shot_id,j.stage FROM renders r
         JOIN remote_jobs m USING(job_id) JOIN jobs j ON j.id=r.job_id
         WHERE r.endpoint=? AND r.phase NOT IN ('queued','verified','failed')""",(endpoint,)).fetchone()
    return dict(row) if row else None


def reserve(path, endpoint, source=None, stage=None, *, candidate=None, remote_name=None, shot=None):
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        if current(db,endpoint):
            return None
        if candidate is not None:
            import video
            if stage!=3 or not source or not remote_name or not video.bind(db,source,candidate,remote_name,shot):
                return None
            target = candidate["job"]
        else:
            target = None
        row = db.execute("""SELECT j.id FROM jobs j JOIN renders r ON j.id=r.job_id
          JOIN shots s ON j.shot_id=s.id WHERE j.state='pending' AND r.phase='queued'
          AND NOT EXISTS(SELECT 1 FROM projects WHERE id=s.project_id AND deleted_at IS NOT NULL)
          AND s.final_id IS NULL
          AND (? IS NULL OR (s.id=? AND EXISTS(SELECT 1 FROM automation WHERE shot=s.id AND mode>0)))
          AND coalesce((SELECT enabled FROM step_config c WHERE c.project_id=s.project_id
              AND c.stage=cast(j.stage AS TEXT) AND (shot_id IS NULL OR shot_id=s.id) AND enabled IS NOT NULL
              ORDER BY shot_id DESC LIMIT 1),1)
          AND s.needs_review=0 AND j.next_at<=unixepoch() AND (? IS NULL OR j.stage=?)
          AND (r.bound_node IS NULL OR r.bound_node=?)
          AND (? IS NULL OR j.stage!=2 OR r.image_kind=(SELECT kind FROM generation_routes WHERE id=?))
          AND (? IS NULL OR j.id=?)
          AND (j.stage=2 OR ? IS NOT NULL)
          AND (j.stage=2 OR (j.id IN (SELECT job FROM allowed_video)
            AND s.id NOT IN (SELECT id FROM blocked_video)))
          ORDER BY j.stage,j.priority,j.id LIMIT 1""",
          (shot,shot,stage,stage,source.target if source else None,source.route if source else None,source.route if source else None,target,target,target)).fetchone()
        if not row:
            if target:
                db.rollback()
            return None
        jid = row[0]
        if source:
            from generation import candidates
            kind = db.execute("SELECT image_kind FROM renders WHERE job_id=?",(jid,)).fetchone()[0] if stage==2 else "video"
            if source.family != "local" or source not in candidates(db,kind):
                return None
            db.execute("UPDATE renders SET route_id=? WHERE job_id=?", (source.route,jid))
            db.execute("""INSERT INTO generation_history(task_key,kind,source,outcome)
                SELECT task_key,?,?,'reserved' FROM jobs WHERE id=?""",
                (kind,f"local/{source.target}",jid))
        db.execute("INSERT INTO remote_jobs(job_id,request_key,phase) VALUES (?,?,'submitting')",
                   (jid,uuid4().hex))
        db.execute("UPDATE renders SET phase='submitting',endpoint=?,changed=unixepoch() WHERE job_id=?",
                   (endpoint,jid))
        db.execute("UPDATE jobs SET state='unknown' WHERE id=?", (jid,))
        event(db,jid,"submission reserved")
        return current(db,endpoint)


def update(path, item, phase, remote=None, progress=None):
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        active = current(db,item["endpoint"])
        if not active or active["request_key"] != item["request_key"]:
            return
        jid = active["job_id"]
        if remote and active["remote_id"] not in (None,remote):
            raise ValueError("remote id mismatch")
        if phase == "unknown" and active["remote_id"]:
            return
        if phase not in ("unknown","failed") and not (remote or active["remote_id"]):
            raise ValueError("missing remote id")
        if active["phase"] == phase and (progress is None or progress == active["progress"]):
            return
        db.execute("""UPDATE remote_jobs SET remote_id=coalesce(?,remote_id),phase=?
                      WHERE job_id=?""", (remote,"unknown" if phase=="unknown" else "submitted",jid))
        db.execute("""UPDATE renders SET phase=?,progress=coalesce(?,progress),changed=unixepoch()
                      WHERE job_id=?""", (phase,progress,jid))
        if phase == "failed":
            db.execute("UPDATE jobs SET state='failed' WHERE id=?", (jid,))
        if active["phase"] != phase:
            event(db,jid,phase)


def complete(path, item, filename, digest, size, *, publish_file=False):
    import asset_names
    with asset_names.publication() as publish, connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        live = current(db,item["endpoint"])
        if not live or live["phase"] != "downloading" or live["request_key"] != item["request_key"]:
            raise ValueError("stale render")
        jid, shot = live["job_id"],live["shot_id"]
        kind = "image" if live["stage"]==2 else "video"
        meta = json.dumps(dict(job_id=jid,sha256=digest,bytes=size,workflow=live["digest"],
                               route=live["route_id"],endpoint=live["endpoint"],remote_id=live["remote_id"]))
        asset = db.execute("""INSERT INTO asset_versions(shot_id,asset_type,version_no,file_path,sources_json)
            SELECT ?,?,coalesce(max(version_no),0)+1,?,? FROM asset_versions
            WHERE shot_id=? AND asset_type=?""", (shot,kind,filename,meta,shot,kind)).lastrowid
        if live["stage"]==3:
            import video
            video.register(db,jid,asset)
        if publish_file:
            filename=publish(db,asset,filename)
        db.execute("""UPDATE renders SET phase='verified',filename=?,sha256=?,bytes=?,
                      changed=unixepoch() WHERE job_id=?""",(filename,digest,size,jid))
        db.execute("UPDATE remote_jobs SET phase='verified' WHERE job_id=?", (jid,))
        db.execute("UPDATE jobs SET state='done' WHERE id=?", (jid,))
        event(db,jid,"verified")

        return filename
