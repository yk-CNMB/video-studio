"""First-frame handoff, stable V1-V3 identities and per-node graph binding."""
import hashlib
import json
import secrets
import seeds

from db import connect
import generation
from jobs import event
import renders
from toolchain import canonical


def plan(db, shot, *, rerun=None):
    """Call inside the same transaction that approves the first frame."""
    row = db.execute("""SELECT a.id,s.priority,s.storyboard_json,s.prompt_json
        FROM shots s JOIN asset_versions a ON a.shot_id=s.id
        WHERE s.id=? AND s.status='VIDEO_PENDING' AND s.needs_review=0
        AND a.asset_type='image' AND a.is_final_selected AND ((a.hard_check_passed)
        OR (s.entry_stage='3' AND s.input_type='image' AND a.file_path=s.input_source)) AND a.cleanup_status='kept'""",(shot,)).fetchone()
    if not row:
        raise ValueError("unapproved first frame")
    frame,priority,board,prompt = row
    old = db.execute("SELECT id FROM video_batches WHERE frame=?",(frame,)).fetchone()
    if old and rerun is None:
        return old[0]
    spec = canonical({"board":json.loads(board or "{}"),"prompt":json.loads(prompt or "{}")})
    if rerun is not None:
        params=json.loads(spec)
        params["board"].pop("motion_prompt",None)
        params["board"]["camera"]=rerun["instruction"]
        if rerun.get("duration_ms"):
            params["board"]["duration_ms"]=rerun["duration_ms"]
        spec=canonical(params)
    if old:
        batch=old[0]
        db.execute("UPDATE video_batches SET spec=? WHERE id=?",(spec,batch))
    else:
        batch=db.execute("INSERT INTO video_batches(shot,frame,spec) VALUES(?,?,?)",(shot,frame,spec)).lastrowid
    base = 1 + secrets.randbelow(seeds.MAX_SEED - 2)
    for i in range(3):
        label = f"V{i+1}"
        key = f"video/{batch}/{label}"
        if rerun is not None:
            key+=f"/review/{rerun['id']}"
        job = db.execute("INSERT INTO jobs(shot_id,stage,priority,task_key) VALUES(?,3,?,?)",
                         (shot,priority,key)).lastrowid
        db.execute("INSERT INTO video_variants(batch,label,seed,job) VALUES(?,?,?,?) ON CONFLICT(batch,label) DO UPDATE SET seed=excluded.seed,job=excluded.job,asset=NULL,workflow_revision=NULL",
                   (batch,label,base+i,job))
        event(db,job,"video candidate queued")
    return batch


def configure(path,node,graph,mapping,output):
    """Register a trusted user export. No new nodes or model choices are inferred."""
    fields = {"image","seed","positive","negative","duration_ms","camera","action"}
    if not {"image","seed"} <= mapping.keys() <= fields or output not in graph:
        raise ValueError("invalid video bindings")
    if len(set(map(tuple,mapping.values()))) != len(mapping):
        raise ValueError("duplicate socket")
    renders.build(graph,mapping,{field:0 for field in mapping})
    with connect(path) as db:
        db.execute("""INSERT INTO video_workflows(node,graph,mapping,output) VALUES(?,?,?,?)
            ON CONFLICT(node) DO UPDATE SET graph=excluded.graph,mapping=excluded.mapping,
            output=excluded.output,revision=revision+1""",
            (node,canonical(graph),canonical(mapping),output))


def pending(db,source,shot=None):
    if source.family!="local" or source not in generation.candidates(db,"video"):
        return None
    row = db.execute("""SELECT v.*,w.graph,w.mapping,w.output,w.revision,m.pattern,m.model FROM ready_video v
        JOIN video_workflows w ON w.node=?
        LEFT JOIN workflows f ON f.node=w.node AND f.kind='video' AND f.active=1 AND f.graph=w.graph AND f.mapping=w.mapping
        LEFT JOIN model_prompts m ON m.workflow=f.id WHERE (? IS NULL OR v.shot=?) ORDER BY v.priority,v.job LIMIT 1""",(source.target,shot,shot)).fetchone()
    return dict(row) if row else None


def bind(db,source,candidate,remote_name,shot=None):
    """Recheck the batch after file transfer and bind atomically with reservation."""
    if pending(db,source,shot)!=candidate:
        return False
    spec = json.loads(candidate["spec"])
    board,prompt = spec["board"],spec["prompt"]
    motion = "，".join(str(board[k]) for k in ("action","camera") if board.get(k))
    seed = seeds.bounded(candidate["seed"])
    if seed != candidate["seed"]:
        db.execute("UPDATE video_variants SET seed=? WHERE job=?", (seed,candidate["job"]))
    values = {"image":remote_name,"seed":seed,
              "positive":"，".join(filter(None,[prompt.get("positive"),motion])),
              "negative":prompt.get("negative",""),"duration_ms":board.get("duration_ms"),
              "camera":board.get("camera",""),"action":board.get("action","")}
    import model_context
    model=model_context.workflow(json.loads(candidate["graph"]),json.loads(candidate["mapping"]))["model"]
    if not candidate.get("pattern"):
        motion=model_context.cached_motion(db,candidate) or motion
        values["positive"]="，".join(filter(None,[prompt.get("description") or prompt.get("positive"),motion]))
    if candidate.get("pattern"):
        from director_tools import render
        values["positive"]=render(candidate["pattern"],board,prompt)
    bound="positive" in json.loads(candidate["mapping"])
    if model or bound:
        db.execute("INSERT INTO rendered_prompts VALUES(?,?,?)",
                   (candidate["job"],model or candidate.get("model") or "",values["positive"] if bound else ""))
    mapping = json.loads(candidate["mapping"])
    template = json.loads(candidate["graph"])
    # Direct image uploads can omit timing. Keep the user's workflow default.
    params = {k:values[k] if values[k] is not None else template[n]["inputs"][field]
              for k,(n,field) in mapping.items()}
    graph = renders.build(template,mapping,params)
    data = canonical(graph)
    db.execute("""INSERT INTO renders(job_id,workflow,digest,output_node,bound_node)
        VALUES(?,?,?,?,?)""",(candidate["job"],data,hashlib.sha256(data.encode()).hexdigest(),
                               candidate["output"],source.target))
    db.execute("UPDATE video_variants SET workflow_revision=? WHERE job=?",
               (candidate["revision"],candidate["job"]))
    return True


def register(db,job,asset):
    row = db.execute("""SELECT v.*,b.shot,b.spec,b.frame FROM video_variants v JOIN video_batches b
        ON b.id=v.batch WHERE v.job=?""",(job,)).fetchone()
    if not row:
        return
    if not db.execute("UPDATE video_variants SET asset=? WHERE job=? AND asset IS NULL",
                      (asset,job)).rowcount:
        raise ValueError("duplicate result")
    applied=db.execute("SELECT model,positive FROM rendered_prompts WHERE job=?",(job,)).fetchone()
    spec=json.loads(row["spec"])
    if applied:
        spec["rendered"]=dict(applied)
        db.execute("UPDATE asset_versions SET sources_json=json_set(sources_json,'$.generator',json(?)) WHERE id=?",
                   (canonical(dict(video=dict(platform="API" if db.execute("SELECT endpoint FROM renders WHERE job_id=?",(job,)).fetchone()[0].startswith("video-api/") else "ComfyUI",model=applied["model"]))),asset))
    db.execute("""UPDATE asset_versions SET variant_label=?,seed=?,parent_id=?,prompt=?,
        sources_json=json_set(sources_json,'$.batch',?,'$.workflow_revision',?) WHERE id=?""",
        (row["label"],str(row["seed"]),row["frame"],canonical(spec),row["batch"],row["workflow_revision"],asset))
    if db.execute("""SELECT count(*) FROM video_variants WHERE batch=? AND asset IS NOT NULL""",
                  (row["batch"],)).fetchone()[0]==3:
        db.execute("""UPDATE shots SET status='VIDEO_REVIEW_PENDING',updated_at=unixepoch()
            WHERE id=? AND status='VIDEO_PENDING' AND needs_review=0 AND EXISTS(
              SELECT 1 FROM asset_versions WHERE id=? AND is_final_selected=1)""",
            (row["shot"],row["frame"]))
        from steps import advance
        advance(db,row["shot"])


def variants(path,batch):
    with connect(path) as db:
        return [dict(row) for row in db.execute("""SELECT v.label,v.seed,v.job,v.asset,j.state,
            j.manual,r.phase,r.endpoint,r.filename FROM video_variants v JOIN jobs j ON v.job=j.id
            LEFT JOIN renders r ON v.job=r.job_id WHERE v.batch=? ORDER BY v.label""",(batch,))]


def defer(path,candidate):
    """Keep the original jobs and seeds, and let other shots proceed."""
    with connect(path) as db:
        rows=db.execute("""UPDATE jobs SET next_at=unixepoch()+300
            WHERE state='pending' AND id IN (SELECT job FROM video_variants WHERE batch=?)
            RETURNING id""",(candidate["batch"],)).fetchall()
        for row in rows:
            event(db,row[0],"first frame unavailable; recheck after 300s")


def retry_failed(path,job):
    """Explicit retry only after confirmed remote failure; retain old evidence."""
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("""SELECT j.* FROM jobs j JOIN video_variants v ON j.id=v.job
            JOIN renders r ON r.job_id=j.id WHERE j.id=? AND j.state='failed'
            AND r.phase='failed' AND v.asset IS NULL""",(job,)).fetchone()
        if not old:
            raise ValueError("not a confirmed video failure")
        new = db.execute("""INSERT INTO jobs(shot_id,stage,priority,task_key)
            VALUES(?,3,?,?)""",(old["shot_id"],old["priority"],f'video/retry/{job}')).lastrowid
        db.execute("UPDATE video_variants SET job=?,workflow_revision=NULL WHERE job=?",(new,job))
        event(db,new,f"retry of {job}; manual release reset")
        return new
