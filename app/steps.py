"""Persist operator decisions independently of generated versions."""
import json
import re
import traceback
import os
from contextvars import ContextVar

STAGES=("1A","1B","2","3","4","5")
scope=ContextVar("active_step",default=None)


def clean(text):
    text=str(text)
    for k,v in os.environ.items():
        if k.startswith("STUDIO_KEY_") and v:
            text=text.replace(v,"[hidden]")
    return re.sub(r"(?i)(bearer |api[_-]?key[=: ]+|sk-)[^\s,]+","[hidden]",text)


def failure(exc):
    return dict(code=getattr(exc,"status_code",None) or getattr(getattr(exc,"response",None),"status_code",None)
                or getattr(exc,"returncode",None) or type(exc).__name__,
                stack=[f"{f.name} ({os.path.basename(f.filename)}:{f.lineno})" for f in traceback.extract_tb(exc.__traceback__)[-7:]])


def log(db,sid,stage,action,state="event",info=None,error=None,provider=None,model=None):
    db.execute("""INSERT INTO step_logs(shot_id,stage,action,status,detail_json,error_message,provider,model)
                VALUES(?,?,?,?,?,?,?,?)""",(sid,stage,action,state,json.dumps(info or {},ensure_ascii=False,default=str),
                clean(error) if error else None,provider,model))


def options(db,sid,stage):
    out={}
    for enabled,raw in db.execute("""SELECT enabled,options FROM step_config WHERE project_id=
        (SELECT project_id FROM shots WHERE id=?) AND (shot_id IS NULL OR shot_id=?) AND stage=? ORDER BY shot_id""",(sid,sid,stage)):
        out.update(json.loads(raw))
        if enabled is not None:
            out["enabled"]=bool(enabled)
    return out


def limited(db,sid,stage):
    return not sid or options(db,sid,stage).get("limit_rounds",True)


def stage_of(status):
    for prefix,name in (("STORYBOARD","1A"),("PROMPT","1B"),("IMAGE","2"),("VIDEO_REVIEW","4"),("AUDITION","4"),
                        ("VIDEO","3"),("AUDIO","4"),("VOICE","4")):
        if status.startswith(prefix):
            return name
    return "5"


def gates(db,s):
    return {k:dict(**options(db,s["id"],k)) for k in STAGES}


def advance(db,sid):
    s=db.execute("SELECT * FROM shots WHERE id=?",(sid,)).fetchone()
    if s["final_id"] or s["status"] in ("SKIPPED","COMPOSED"):
        return
    config=gates(db,s)
    idx=STAGES.index(stage_of(s["status"]))
    while idx<len(STAGES) and not config[STAGES[idx]].get("enabled",True):
        stage=STAGES[idx]
        if stage=="1A":
            db.execute("UPDATE direction SET state='approved' WHERE reserved_shot=?",(sid,))
        idx+=1
        status=("STORYBOARD_PENDING","PROMPT_PENDING","IMAGE_PENDING","VIDEO_PENDING",
                "VIDEO_REVIEW_PENDING","COMPOSE_PENDING","SKIPPED")[idx]
        db.execute("UPDATE shots SET status=? WHERE id=?",(status,sid))
        if stage=="3":
            db.execute("UPDATE jobs SET state='paused' WHERE shot_id=? AND stage=3 AND state='pending'",(sid,))
        log(db,sid,stage,"已按配置跳过","skipped")


def snapshot_settings(db,sid):
    cfg=gates(db,db.execute("SELECT id FROM shots WHERE id=?",(sid,)).fetchone())
    base=dict(db.execute("SELECT key,value FROM system_settings"))
    for entry in cfg.values():
        entry.setdefault("enabled",True)
    cfg["1A"].setdefault("require_storyboard_approval",bool(base.get("require_storyboard_approval")))
    cfg["2"].setdefault("max_qc_rounds",base.get("max_qc_rounds",4))
    cfg["3"]["allow_cloud_video_fallback"]=False
    cfg["3"].setdefault("pause_before_video",False)
    cfg["3"].setdefault("image_priority","all")
    cfg["5"].setdefault("separate",False)
    return cfg


def apply_preset(db,pid,sid,config):
    db.execute("DELETE FROM step_config WHERE project_id=? AND shot_id IS ?",(pid,sid))
    for stage in STAGES:
        opts=dict(config[stage])
        enabled=opts.pop("enabled")
        db.execute("INSERT INTO step_config VALUES(?,?,?,?,?)",(pid,sid,stage,enabled,json.dumps(opts)))


def start(db,sid,preset):
    import automation
    if preset:
        pid=db.execute("SELECT project_id FROM shots WHERE id=?",(sid,)).fetchone()[0]
        apply_preset(db,pid,sid,preset)
    advance(db,sid)
    automation.set_mode(db,sid,1)


def inject(db,eid,text,preset=None):
    if not text.strip():
        raise ValueError("请输入镜头文本")
    ids=[r[0] for r in db.execute("SELECT id FROM world_bible WHERE project_id=(SELECT project_id FROM episodes WHERE id=?)",(eid,))]
    sid=db.execute("""INSERT INTO shots(episode_id,story_episode,shot_no,input_type,input_source,status)
        SELECT ?,?,coalesce(max(shot_no),0)+1,'text',?,'STORYBOARD_PENDING' FROM shots WHERE story_episode=?""",
        (eid,eid,text,eid)).lastrowid
    db.execute("""INSERT INTO direction(episode,part,excerpt,cast_json,reserved_shot)
        SELECT ?,coalesce(max(part),0)+1,?,?,? FROM direction WHERE episode=?""",(eid,text,json.dumps(ids),sid,eid))
    log(db,sid,"1A","文本导入")
    start(db,sid,preset)
    return sid


def choose(db,s,stage,asset):
    sid=s["id"]
    kind={"2":"image","3":"video","4":"audio"}[stage]
    row=db.execute("SELECT * FROM asset_versions WHERE id=? AND shot_id=? AND asset_type=? AND cleanup_status='kept'",
                   (asset,sid,kind)).fetchone()
    if not row:
        raise ValueError("素材与镜头或步骤不匹配")
    if row["hard_check_passed"]==0:
        raise ValueError("未通过硬检")
    if stage=="2" and not row["hard_check_passed"]:
        raise ValueError("首帧尚未通过完整质检")
    db.execute("UPDATE asset_versions SET is_final_selected=0 WHERE shot_id=? AND asset_type=?",(sid,kind))
    db.execute("UPDATE asset_versions SET is_final_selected=1 WHERE id=?",(asset,))
    if stage=="2":
        import video
        db.execute("UPDATE image_runs SET phase='review' WHERE shot=? AND phase NOT IN ('passed','review')",(sid,))
        db.execute("UPDATE shots SET status='VIDEO_PENDING' WHERE id=?",(sid,))
        if options(db,sid,"3").get("enabled",True):
            video.plan(db,sid)
    elif stage=="3":
        db.execute("UPDATE auditions SET main_video=? WHERE shot=?",(asset,sid))
        db.execute("UPDATE shots SET status='VIDEO_REVIEW_PENDING' WHERE id=?",(sid,))
    else:
        db.execute("UPDATE shots SET status='COMPOSE_PENDING' WHERE id=?",(sid,))
    advance(db,sid)


def schedule(db,s,stage,data):
    import direction
    sid=s["id"]
    message=data.message.strip()
    if data.to_rule and message:
        db.execute("""INSERT INTO director_rulebook(project_id,category,rule_text,source_feedback,enabled)
            VALUES(?,?,?,?,0)""",(s["project_id"],"audio" if stage=="4" else "visual",
            " ".join(message.split()),message))
    if stage in ("1A","1B","2"):
        db.execute("UPDATE image_runs SET phase='review' WHERE shot=? AND phase NOT IN ('passed','review')",(sid,))
        db.execute("UPDATE shots SET qc_round=0 WHERE id=?",(sid,))
        db.execute("UPDATE asset_versions SET is_final_selected=0 WHERE shot_id=?",(sid,))
    if stage=="1A":
        changed=db.execute("""UPDATE direction SET state='pending',version=version+1,feedback=?,context_json=NULL
            WHERE reserved_shot=?""",(message,sid))
        if not changed.rowcount:
            raise ValueError("该镜头没有独立文本，请使用文本入口新建镜头")
        db.execute("UPDATE shots SET status='STORYBOARD_PENDING',prompt_json=NULL WHERE id=?",(sid,))
    if stage=="1B":
        if data.prompt:
            p=direction.Prompt.model_validate(data.prompt)
            for ref in p.references:
                if not db.execute("""SELECT 1 FROM entity_references e JOIN world_bible w ON w.id=e.entity_id
                    WHERE e.id=? AND e.active AND w.project_id=?""",(ref.id,s["project_id"])).fetchone():
                    raise ValueError("参考图不在本项目中")
            db.execute("UPDATE shots SET prompt_json=?,status='IMAGE_PENDING' WHERE id=?",(p.model_dump_json(),sid))
            changed=db.execute("UPDATE prompt_tasks SET version=version+1,feedback=? WHERE shot=? RETURNING version",
                               (message,sid)).fetchone()
            if changed:
                db.execute("INSERT INTO prompt_versions VALUES(?,?,?,?)",(sid,changed[0],p.model_dump_json(),message))
        else:
            db.execute("UPDATE prompt_tasks SET version=version+1,feedback=? WHERE shot=?",(message,sid))
            db.execute("UPDATE shots SET status='PROMPT_PENDING',prompt_json=NULL WHERE id=?",(sid,))
    if stage=="2":
        status="IMAGE_QC_PENDING" if s["input_type"]=="image" else "IMAGE_PENDING"
        db.execute("UPDATE shots SET status=? WHERE id=?",(status,sid))
    advance(db,sid)
