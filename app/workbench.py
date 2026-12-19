import asset_names
import asyncio
import json
import os
import storage
import re
import threading
import time
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException, Request
from pydantic import BaseModel,Field,SecretStr

import casting

import direction
import director
import intake
import maintenance
import planning
import plugins
import steps
import story
import workspace
from db import connect,settings

Stage=Literal["1A","1B","2","3","4","5"]


class Project(BaseModel):
    pace:planning.Pace=Field(default_factory=planning.Pace)
    title:str=Field(min_length=1,max_length=150)
    text:str=Field(default="",max_length=4000000)
    description:str=Field(default="",max_length=2000)


class Continuity(BaseModel):
    notes:str=Field(max_length=1800)
    use_previous:bool=True


class Entity(BaseModel):
    name:str=Field(min_length=1,max_length=120)
    kind:str="角色"
    description:str=""
    voice:str=""


class Rule(BaseModel):
    category:Literal["visual","audio"]
    text:str=Field(min_length=1,max_length=50000)
    template:bool=False
    enabled:bool=True


class Config(BaseModel):
    enabled:bool|None=None
    options:dict={}
    confirmed:bool=False
    reset:bool=False


class Action(BaseModel):
    action:Literal["run","approve","reject","redo","select","mix","confirm","release","save","retry_cleanup"]
    message:str=""
    prompt:dict|None=None
    to_rule:bool=False
    asset:int|None=None
    video:int|None=None
    audio:int|None=None
    composition:int|None=None
    gain:float=Field(default=1.0,ge=0.1,le=1.5)
    version:int|None=None
    revision:int|None=None


class Key(BaseModel):
    value:SecretStr


def current(db,pid,sid):
    row=db.execute("""SELECT s.* FROM shots s JOIN projects p ON s.project_id=p.id
        WHERE p.deleted_at IS NULL AND s.id=? AND p.id=?""",(sid,pid)).fetchone()
    if not row:
        raise HTTPException(404,"项目中没有此镜头")
    return row


def plan(path,s,data,separator=None):
    import composition
    import assembly
    import media8
    sid=s["id"]
    with connect(path) as db:
        def pick(kind,uid):
            return db.execute("""SELECT * FROM asset_versions WHERE shot_id=? AND asset_type=?
                AND cleanup_status='kept' AND ((? IS NULL AND is_final_selected) OR id=?)""",(sid,kind,uid,uid)).fetchone()
        video=pick("video",data.video)
        audio=pick("audio",data.audio)
        aid=db.execute("SELECT id,phase FROM auditions WHERE shot=? AND archived=0",(sid,)).fetchone()
        opts=steps.options(db,sid,"5")
        skip=not steps.options(db,sid,"4").get("enabled",True) or s["entry_stage"]=="5"
    if not video or (data.audio and not audio):
        raise ValueError("请先选择本镜头的视频和可用音频")
    if opts.get("separate"):
        if not separator or not aid or skip:
            raise ValueError("需完成选秀并接入人声分离器，已停止合成以避免叠加原声人声")
        return asyncio.run(composition.separated_shot(path,aid["id"],separator,
            video=video["id"],audio=audio["id"] if audio else None,gain=data.gain))
    if not skip:
        if not aid or aid["phase"]!="ready":
            raise ValueError("需要完成选秀或明确跳过阶段 4")
        return composition.plan_shot(path,aid["id"],video=video["id"],audio=audio["id"] if audio else None,gain=data.gain)
    if data.audio:
        raise ValueError("跳过阶段 4 时无法验证台词时间轴")
    name=video["file_path"]
    info=media8.probe(name,"v")
    recipe=dict(video=video["id"],audio=None,gain=data.gain,video_file=name,native=True,ambience=None,music=None,
                size=[info["width"],info["height"]],duration=info["ms"],clips=[],spoken=[],
                hashes={name:assembly.digest(name)})
    with story.transaction(path) as db:
        return composition.save(db,s["story_episode"],sid,recipe)


def finalize(path,s,cid):
    import assembly
    import composition
    row=composition.read(path,cid)
    if row["shot"]!=s["id"] or row["state"]!="passed" or assembly.digest(row["filename"])!=row["digest"]:
        raise ValueError("成片归属或文件校验失败")
    with story.transaction(path) as db:
        import screening
        screening.check_final(db,s["id"],cid)
        composition.validate(db,row)
        if not db.execute("""UPDATE shots SET final_id=?,confirmed_at=unixepoch() WHERE id=?
            AND (final_id IS NULL OR final_id=?)""",(cid,s["id"],cid)).rowcount:
            raise ValueError("已锁定其他版本")
        db.execute("UPDATE compositions SET confirmed_at=coalesce(confirmed_at,unixepoch()) WHERE id=?",(cid,))
        db.execute("UPDATE asset_versions SET is_final_selected=(id=?) WHERE shot_id=? AND asset_type='final'",
                   (row["final_asset"],s["id"]))
        for asset in db.execute("""SELECT * FROM asset_versions WHERE shot_id=? AND asset_type!='final'
            AND file_path!=? AND cleanup_status!='deleted'""",(s["id"],s["input_source"])):
            digest=json.loads(asset["sources_json"]).get("sha256")
            if digest:
                db.execute("INSERT OR IGNORE INTO cleanup_queue(asset,composition,digest) VALUES(?,?,?)",
                    (asset["id"],cid,digest))
    cleanup(path,cid)


def cleanup(path,cid):
    import assembly
    with connect(path) as db:
        rows=db.execute("""SELECT q.asset,q.digest,a.file_path FROM cleanup_queue q JOIN asset_versions a ON a.id=q.asset
            JOIN shots s ON s.id=a.shot_id WHERE s.final_id=q.composition AND q.composition=? AND q.state!='deleted'""",(cid,)).fetchall()
    for aid,digest,name in rows:
        try:
            if not re.fullmatch(asset_names.STEM+r"\.(mp4|wav|png|jpg|webp|mkv|webm)",name):
                raise ValueError("非平台生成路径，保留")
            with story.transaction(path) as db:
                if db.execute("""SELECT 1 FROM asset_versions WHERE file_path=? AND id!=?
                    UNION SELECT 1 FROM entity_references WHERE filename=?
                    UNION SELECT 1 FROM shots WHERE input_source=?
                    UNION SELECT 1 FROM compositions WHERE filename=? OR (state='pending' AND instr(recipe,?)>0)""",
                    (name,aid,name,name,name,name)).fetchone():
                    raise ValueError("仍有引用，保留")
            with workspace.directory() as root:
                import hashlib
                fd=storage.open(name,storage.NOFOLLOW|os.O_RDONLY,dir_fd=root)
                with os.fdopen(fd,"rb") as f:
                    if hashlib.file_digest(f,"sha256").hexdigest()!=digest or not os.path.samestat(
                            os.fstat(fd),storage.stat(name,dir_fd=root,follow_symlinks=False)):
                        raise ValueError("清理前校验不匹配，保留")
                storage.unlink(name,dir_fd=root)
                storage.sync(root)
            state,error="deleted",None
        except (OSError,ValueError) as exc:
            state,error="failed",str(exc)
        with connect(path) as db:
            db.execute("UPDATE cleanup_queue SET state=?,error=? WHERE asset=?",(state,error,aid))
            if not error:
                db.execute("UPDATE asset_versions SET cleanup_status='deleted' WHERE id=?",(aid,))


def mount(app,path,rows,stream,reader):
    import automation
    locks=[threading.RLock() for _ in range(67)]
    def require(pid,eid=None):
        if not rows("SELECT 1 FROM projects WHERE id=? AND deleted_at IS NULL",pid):
            raise HTTPException(404,"项目不存在")
        if eid and not rows("SELECT 1 FROM episodes WHERE id=? AND project_id=?",eid,pid):
            raise HTTPException(404,"项目中没有此分集")

    @app.get("/projects")
    def projects():
        return rows("SELECT id,title,description,deleted_at FROM projects ORDER BY id DESC")

    def read_preset(uid):
        if uid is None:
            return None
        found=rows("SELECT config FROM production_presets WHERE id=?",uid)
        if not found:
            raise HTTPException(404,"找不到制作预设")
        return json.loads(found[0]["config"])

    @app.get("/production-presets")
    def presets():
        return rows("SELECT id,name FROM production_presets ORDER BY id DESC")

    @app.post("/projects/{pid}/shots/{sid}/presets")
    def save_preset(pid:int,sid:int,name:str):
        if not 1<=len(name.strip())<=60:
            raise HTTPException(422,"预设名称需要 1 到 60 个字")
        with story.transaction(path) as db:
            current(db,pid,sid)
            config=steps.snapshot_settings(db,sid)
            result=db.execute("INSERT OR IGNORE INTO production_presets(name,config) VALUES(?,?)",
                              (name.strip(),json.dumps(config)))
            if not result.rowcount:
                raise HTTPException(409,"已有同名预设，请换个名字")
            return {"id":result.lastrowid}

    @app.put("/projects/{pid}/presets/{uid}")
    def use_preset(pid:int,uid:int,sid:int|None=None):
        require(pid)
        config=read_preset(uid)
        with story.transaction(path) as db:
            if sid is not None:
                s=current(db,pid,sid)
                if s["final_id"] or s["lock_token"] or db.execute(
                        "SELECT 1 FROM automation WHERE shot=? AND mode>0",(sid,)).fetchone():
                    raise HTTPException(409,"请先暂停制作，已锁定的成片不能更改")
                steps.apply_preset(db,pid,sid,config)
                steps.advance(db,sid)
                steps.log(db,sid,steps.stage_of(s["status"]),"套用制作预设",info={"preset":uid})
            else:
                steps.apply_preset(db,pid,None,config)

    @app.post("/projects")
    def create(item:Project):
        pid,episodes=story.import_novel(path,item.title,(item.text.strip() or "第1集").encode(),description=item.description)
        if item.text.strip():
            with story.transaction(path) as db:
                for eid in episodes:
                    body=db.execute("SELECT body FROM episodes WHERE id=?",(eid,)).fetchone()[0]
                    for _,items in planning.episodes(body,item.pace.model_copy(update={"minutes":0})):
                        planning.insert(db,eid,items,item.pace,None)
        return {"id":pid}

    @app.post("/projects/{pid}/import")
    def append_novel(pid:int,item:Project,preset:int|None=None):
        config=read_preset(preset)
        require(pid)
        with story.transaction(path) as db:
            return planning.append(db,pid,item.text,item.pace,config)

    @app.post("/plan")
    def plan_preview(item:Project):
        return planning.preview(item.text,item.pace)

    @app.put("/projects/{pid}/shots/{sid}/continuity")
    def continuity(pid:int,sid:int,item:Continuity):
        with story.transaction(path) as db:
            current(db,pid,sid)
            db.execute("""INSERT INTO continuity VALUES(?,?,?) ON CONFLICT(shot) DO UPDATE SET
                notes=excluded.notes,use_previous=excluded.use_previous""",(sid,item.notes,item.use_previous))
            steps.log(db,sid,"1A","记录镜头衔接",info=item.model_dump())

    @app.delete("/projects/{pid}")
    def remove(pid:int):
        require(pid)
        with story.transaction(path) as db:
            if db.execute("""SELECT 1 FROM jobs j JOIN shots s ON s.id=j.shot_id
                WHERE s.project_id=? AND j.state IN ('running','unknown')""",(pid,)).fetchone():
                raise ValueError("请先核对正在运行或未知状态的任务")
            db.execute("UPDATE automation SET mode=0,paused=1,version=version+1,note='已暂停' WHERE shot IN (SELECT id FROM shots WHERE project_id=?)",(pid,))
            db.execute("UPDATE projects SET deleted_at=unixepoch() WHERE id=?",(pid,))

    @app.post("/projects/{pid}/restore")
    def restore(pid:int):
        rows("UPDATE projects SET deleted_at=NULL WHERE id=?",pid)

    @app.get("/projects/{pid}/storyboard")
    def episode_board(pid:int,episode:str):
        require(pid,episode)
        with connect(path) as db:
            db.execute("BEGIN")
            shots=db.execute("""SELECT s.id,s.shot_no,s.status,s.input_type,s.final_id,
                CASE WHEN s.input_type='text' THEN substr(s.input_source,1,160) END excerpt,
                p.scene,p.goal_ms,c.notes,coalesce(c.use_previous,1) inherit,
                json_extract(snap.payload,'$.previous_notes') original,
                snap.revision, json_extract(s.storyboard_json,'$.framing') framing,
                json_extract(s.storyboard_json,'$.camera') camera,
                json_extract(s.storyboard_json,'$.action') action,
                json_extract(s.storyboard_json,'$.transition') transition,
                json_extract(s.storyboard_json,'$.duration_ms') duration,
                (SELECT a.id FROM asset_versions a WHERE a.shot_id=s.id AND a.asset_type='image'
                 AND a.cleanup_status='kept' AND (a.is_final_selected OR a.is_best_so_far)
                 ORDER BY a.is_final_selected DESC,a.id DESC LIMIT 1) image
                FROM shots s LEFT JOIN shot_plans p ON p.shot=s.id
                LEFT JOIN continuity c ON c.shot=s.id LEFT JOIN prompt_tasks t ON t.shot=s.id
                LEFT JOIN shot_snapshots snap ON snap.shot_id=s.id AND snap.revision=t.snapshot_revision
                WHERE s.project_id=? AND s.story_episode=? ORDER BY s.shot_no""",(pid,episode)).fetchall()
            result=[]
            for row in shots:
                item=dict(row)
                if result:
                    prior=result[-1]["notes"]
                    change=result[-1]["scene"]!=item["scene"]
                else:
                    opening=planning.context(db,item["id"])
                    prior=opening.get("previous_notes")
                    change=opening.get("scene_change",False)
                item["previous"]=prior or ""
                item["scene_change"]=change
                item["changed"]=bool(item["inherit"] and item["revision"] and
                    (item["original"] or "").strip()!=item["previous"].strip())
                item["stage"]=steps.stage_of(item["status"])
                result.append(item)
            return result

    @app.get("/projects/{pid}")
    def project(pid:int):
        require(pid)
        return dict(episodes=rows("SELECT id,title,seq FROM episodes WHERE project_id=? ORDER BY seq",pid),
            shots=rows("""SELECT s.id,s.shot_no,s.story_episode,s.status,s.input_type,s.final_id,(SELECT scene FROM shot_plans WHERE shot=s.id) scene,
                substr(s.input_source,1,55) excerpt FROM shots s JOIN episodes e ON e.id=s.story_episode
                WHERE s.project_id=? ORDER BY e.seq,s.shot_no""",pid),
            people=rows("""SELECT w.*,v.voice,(SELECT max(id) FROM entity_references WHERE entity_id=w.id AND active) ref
                FROM world_bible w LEFT JOIN voice_bindings v ON v.entity=w.id WHERE project_id=?""",pid),
            rules=rows("SELECT * FROM director_rulebook WHERE project_id=? ORDER BY id DESC",pid),
            defaults=rows("SELECT * FROM step_config WHERE project_id=? AND shot_id IS NULL",pid))

    @app.post("/projects/{pid}/entities")
    def entity(pid:int,item:Entity,who:int|None=None):
        require(pid)
        if who is None:
            who=story.entity(path,pid,item.name,item.description,item.kind)
        elif not rows("""UPDATE world_bible SET entity_name=?,entity_type=?,physical_state=?,updated_at=unixepoch()
                  WHERE project_id=? AND id=? RETURNING id""",item.name,item.kind,item.description,pid,who):
            raise HTTPException(404)
        if item.voice:
            casting.voice(path,who,item.voice)
        return {"id":who}

    @app.post("/projects/{pid}/rules")
    def rule(pid:int,item:Rule,rid:int|None=None):
        require(pid)
        values=(item.category,item.text,item.template,item.enabled,pid)
        if rid is None:
            return rows("INSERT INTO director_rulebook(category,rule_text,template,enabled,project_id) VALUES(?,?,?,?,?) RETURNING id",*values)
        if not rows("""UPDATE director_rulebook SET category=?,rule_text=?,template=?,enabled=?,revision=revision+1
                        WHERE project_id=? AND id=? RETURNING id""",*values,rid):
            raise HTTPException(404)

    @app.post("/projects/{pid}/shots")
    def inject(pid:int,eid:str,request:Request,entry:Literal["1A","2","3","4","5"],who:int|None=None,preset:int|None=None):
        config=read_preset(preset)
        require(pid,eid)
        size=int(request.headers.get("content-length",0))
        if not 0<size<=(120000 if entry=="1A" else 8*1024**3):
            raise HTTPException(413)
        if entry=="1A":
            import anyio
            raw=anyio.from_thread.run(request.body)
            with story.transaction(path) as db:
                return {"id":steps.inject(db,eid,raw.decode(),config)}
        number=rows("SELECT coalesce(max(shot_no),0)+1 n FROM shots WHERE story_episode=?",eid)[0]["n"]
        sid=intake.ingest(path,reader(request),size,eid,shot_no=None if who else number,entity=who,entry=entry,replace=True)
        if who is None:
            with story.transaction(path) as db:
                steps.log(db,sid,entry,"上传素材")
                steps.start(db,sid,config)
        return {"id":sid}

    @app.api_route("/projects/{pid}/play/{kind}/{uid}",methods=["GET","HEAD"])
    def play(request:Request,pid:int,kind:Literal["ref","master","asset","proxy"],uid:int):
        require(pid)
        sql={"ref":"SELECT filename FROM entity_references r JOIN world_bible w ON w.id=r.entity_id WHERE r.id=? AND w.project_id=? AND active",
             "master":"SELECT filename FROM compositions c JOIN episodes e ON c.episode=e.id WHERE c.id=? AND e.project_id=? AND c.state='passed'",
             "asset":"SELECT file_path filename FROM asset_versions a JOIN shots s ON s.id=a.shot_id WHERE a.id=? AND project_id=? AND cleanup_status='kept'",
             "proxy":"""SELECT json_extract(j.value,'$.proxy') filename FROM auditions a JOIN shots s ON a.shot=s.id,
                    json_each(a.data,'$.videos') j WHERE a.archived=0 AND json_extract(j.value,'$.id')=? AND s.project_id=?"""}
        data=rows(sql[kind],uid,pid)
        if not data:
            raise HTTPException(404)
        return stream(data[0]["filename"],request)

    @app.put("/projects/{pid}/settings/{stage}")
    def configure(pid:int,stage:Stage,item:Config,sid:int|None=None):
        require(pid)
        allowed={"1A":{"require_storyboard_approval","max_qc_rounds"},"2":{"max_qc_rounds"},"3":{"allow_cloud_video_fallback","pause_before_video","image_priority"},"4":{"max_qc_rounds"},"5":{"separate","max_qc_rounds"}}
        for key in ("1A","2","4","5"):
            allowed[key].add("limit_rounds")
        if item.options.keys()-allowed.get(stage,set()):
            raise ValueError("设置不属于此步骤")
        for key,value in item.options.items():
            if key=="image_priority":
                if value not in ("all","project","available"):
                    raise ValueError("无效的图片排队方式")
            elif key=="max_qc_rounds":
                if type(value)!=int or not 2<=value<=100:
                    raise ValueError("审查轮次必须在 2–100 之间")
            elif type(value)!=bool:
                raise ValueError("开关值无效")
        if item.options.get("allow_cloud_video_fallback") and not item.confirmed:
            raise HTTPException(403,"需要二次确认")
        with story.transaction(path) as db:
            if sid is not None:
                current(db,pid,sid)
            db.execute("DELETE FROM step_config WHERE project_id=? AND shot_id IS ? AND stage=?",(pid,sid,stage))
            if not item.reset:
                db.execute("INSERT INTO step_config VALUES(?,?,?,?,?)",(pid,sid,stage,item.enabled,json.dumps(item.options)))
            for shot in db.execute("SELECT id FROM shots WHERE project_id=? AND (? IS NULL OR id=?)",(pid,sid,sid)).fetchall():
                if stage=="2" and (item.reset or item.enabled):
                    import quality
                    quality.extend(db,shot[0],direction.bounds(db,shot[0],"2"))
                steps.advance(db,shot[0])
                steps.log(db,shot[0],stage,"配置更新","event",item.model_dump())

    @app.get("/projects/{pid}/shots/{sid}")
    def detail(pid:int,sid:int):
        with connect(path) as db:
            s=current(db,pid,sid)
            config=steps.gates(db,s)
            import model_context
            targets=model_context.targets(db)
            planned=model_context.source_info(db,sid,json.loads(s["prompt_json"])) if s["prompt_json"] else None
            planning_info=planning.context(db,sid)
            continuity_row=db.execute("SELECT notes,use_previous FROM continuity WHERE shot=?",(sid,)).fetchone()
            if continuity_row:
                planning_info.update(dict(continuity_row))
            video_wait=automation.video_wait(db,sid) if s["status"]=="VIDEO_PENDING" else ""
        boards=rows("""SELECT d.id,d.state,d.version,d.feedback,v.board FROM direction d LEFT JOIN direction_versions v
            ON v.segment=d.id AND v.version=d.version WHERE d.reserved_shot=? OR d.id=(SELECT segment FROM prompt_tasks WHERE shot=?)""",sid,sid)
        auto=rows("SELECT mode,note FROM automation WHERE shot=?",sid)
        return dict(shot=dict(s),targets=targets,prompt_target=json.loads(planned[0]) if planned else None,planning=planning_info,video_wait=video_wait,automation=auto[0] if auto else dict(mode=0,note=""),stage=steps.stage_of(s["status"]),config=config,board=boards[0] if boards else None,
            review_reports=rows("SELECT stage,sample,report FROM review_reports WHERE shot=?",sid),
            drafts=rows("""SELECT v.version,v.board FROM direction_versions v JOIN direction d ON d.id=v.segment
                WHERE d.reserved_shot=? ORDER BY v.version DESC LIMIT 12""",sid),
            assets=rows("""SELECT id,asset_type,version_no,variant_label,qc_score,qc_feedback_json,hard_check_passed,
                is_final_selected,is_best_so_far,prompt,seed,cleanup_status,json_extract(sources_json,'$.generator') generator FROM asset_versions WHERE shot_id=? ORDER BY id DESC""",sid),
            logs=rows("""SELECT * FROM step_logs WHERE shot_id=? AND (id IN
                (SELECT id FROM step_logs WHERE shot_id=? ORDER BY id DESC LIMIT 250) OR id IN
                (SELECT id FROM step_logs WHERE shot_id=? AND status='error' ORDER BY id DESC LIMIT 50))
                ORDER BY id DESC""",sid,sid,sid),
            jobs=rows("""SELECT j.id,j.stage,j.state,j.manual,j.retries,r.progress,r.phase,v.label,n.name FROM jobs j
                LEFT JOIN renders r ON r.job_id=j.id LEFT JOIN generation_routes g ON g.id=r.route_id
                LEFT JOIN compute_nodes n ON n.id=g.node_id LEFT JOIN video_variants v ON v.job=j.id WHERE j.shot_id=?""",sid),
            events=rows("SELECT e.*,j.stage,j.retries FROM job_events e JOIN jobs j ON j.id=e.job_id WHERE j.shot_id=? ORDER BY e.id DESC LIMIT 60",sid),
            reviews=rows("""SELECT q.run,q.round,q.step,q.result,json_extract(q.inputs,'$.criterion') criterion,
                json_extract(q.inputs,'$.images[1].id') opponent,json_extract(q.inputs,'$.images[0].id') candidate FROM qc_reviews q JOIN image_runs i ON q.run=i.id WHERE i.shot=? ORDER BY q.run DESC,q.revision""",sid),
            audition=rows("SELECT id,phase,main_video,json_extract(data,'$.videos') videos FROM auditions WHERE shot=? AND archived=0",sid),
            dialogue=rows("SELECT * FROM dialogue_segments WHERE audition IN (SELECT id FROM auditions WHERE shot=? AND archived=0) ORDER BY ordinal",sid),
            masters=rows("SELECT id,state,revision,duration_ms,confirmed_at FROM compositions WHERE shot=? ORDER BY id DESC",sid),
            checks=rows("SELECT * FROM composition_checks WHERE composition IN (SELECT id FROM compositions WHERE shot=?) ORDER BY composition DESC,attempt DESC",sid),
            cleanup=rows("SELECT * FROM cleanup_queue WHERE composition=?",s["final_id"]))

    @app.put("/keys/{uid}")
    def key(uid:int,data:Key):
        if not rows("SELECT 1 FROM api_providers WHERE id=?",uid):
            raise HTTPException(404)
        name="STUDIO_KEY_WEB_"+str(uid)
        target=maintenance.private(path)/name
        value=data.value.get_secret_value().strip()
        if value:
            draft=target.with_suffix("."+uuid4().hex)
            draft.write_text(value,encoding="utf8")
            os.replace(draft,target)
            os.environ[name]=value
        else:
            target.unlink(missing_ok=True)
            os.environ.pop(name,None)
        rows("UPDATE api_providers SET api_key_ref=? WHERE id=?",name if value else None,uid)

    import director_tools
    director_tools.mount(app,path,current,require,locks)
    @app.post("/projects/{pid}/shots/{sid}/{stage}")
    def submitted_action(pid:int,sid:int,stage:Stage,data:Action):
        return execute(pid,sid,stage,data)

    def execute(pid,sid,stage,data,*,expected_version=None):
        lock=locks[sid%len(locks)]
        if not lock.acquire(False):
            raise HTTPException(409,"当前镜头操作中")
        try:
            with story.transaction(path) as db:
                s=current(db,pid,sid)
                if expected_version is not None and not db.execute(
                        "SELECT 1 FROM automation WHERE shot=? AND version=? AND mode=1",
                        (sid,expected_version)).fetchone():
                    raise HTTPException(409,"播放状态已改变")
                if data.revision is not None and data.revision!=s["edit_seq"]:
                    raise HTTPException(409,"镜头已更新，请刷新")
                if s["final_id"] and data.action!="retry_cleanup":
                    raise HTTPException(409,"成片已锁定")
                if not steps.options(db,sid,stage).get("enabled",True):
                    raise HTTPException(409,"该步骤已关闭")
                if steps.STAGES.index(stage)<steps.STAGES.index(s["entry_stage"]):
                    raise HTTPException(409,"该步骤在素材入口之前")
                if s["lock_token"] or db.execute("SELECT 1 FROM jobs WHERE shot_id=? AND state IN ('running','unknown')",(sid,)).fetchone():
                    raise HTTPException(409,"等待执行器或未知请求核对")
                auto_version=db.execute("SELECT coalesce((SELECT version FROM automation WHERE shot=?),0)",(sid,)).fetchone()[0]
                db.execute("UPDATE shots SET edit_seq=edit_seq+1 WHERE id=?",(sid,))
                steps.log(db,sid,stage,data.action,"running",dict(message=data.message,asset=data.asset))
            start=time.monotonic()
            token=steps.scope.set((sid,stage))
            try:
                result=operate(s,stage,data)
                state="waiting" if result in ("waiting","blocked","unknown") else "error" if (
                    result in ("invalid","hold","disconnected") or result=="review" and stage!="4") else "done"
                with story.transaction(path) as db:
                    steps.advance(db,sid)
                    if data.action in ("approve","reject","redo","save","select") and db.execute(
                            "SELECT 1 FROM automation WHERE shot=? AND version=? AND paused=0",(sid,auto_version)).fetchone():
                        automation.set_mode(db,sid,1)
                    if result in ("queued","rendering") and not db.execute(
                            "SELECT 1 FROM automation WHERE shot=?", (sid,)).fetchone():
                        automation.set_mode(db,sid,2)
                    elif result in ("queued","rendering") and data.revision is not None:
                        db.execute("UPDATE automation SET mode=2,paused=0,due=0,note='等待渲染' WHERE shot=? AND mode=0 AND version=?",
                                   (sid,auto_version))
                    message={"invalid":"模型回复校验未通过，请查看字段和回复片段","disconnected":"请检查审查 API 连接后继续。",
                             "hold":"未达到自动放行标准，请查看候选对比与检查结果","review":"需要人工检查，请查看本步审查结果"}.get(result)
                    if result=="review" and stage=="2":
                        import quality
                        message=quality.explanation(db,sid)
                    steps.log(db,sid,stage,data.action,state,dict(result=result,message=message,ms=round(1000*(time.monotonic()-start))),
                              message if state=="error" else None)
                return {"result":result,**({"message":message} if message else {})}
            except Exception as exc:
                info=steps.failure(exc)
                info.update(ms=round(1000*(time.monotonic()-start)),retry=s["retry_count"])
                with connect(path) as db:
                    steps.log(db,sid,stage,data.action,"error",info,str(exc) or type(exc).__name__)
                raise HTTPException(409,steps.clean(str(exc) or type(exc).__name__)) from exc
            finally:
                steps.scope.reset(token)
        finally:
            lock.release()

    def operate(s,stage,d):
        sid=s["id"]
        action=d.action
        if action=="select" and stage in ("2","3","4"):
            with story.transaction(path) as db:
                steps.choose(db,s,stage,d.asset)
            return "selected"
        if action in ("redo","save") and stage in ("1A","1B","2"):
            with story.transaction(path) as db:
                if stage in ("1A","1B","2") and db.execute("SELECT 1 FROM auditions WHERE shot=? AND archived=0",(sid,)).fetchone():
                    raise ValueError("该镜头已有选秀时间轴，请先另建镜头以保留历史版本")
                steps.schedule(db,s,stage,d)
            return "pending"
        if stage=="1A":
            segment=rows("SELECT * FROM direction WHERE reserved_shot=?",sid)[0]
            if action=="approve":
                direction.approve(path,segment["id"],d.version)
                return "approved"
            if action=="reject":
                direction.reject(path,segment["id"],d.version,d.message)
                return "pending"
            if action=="run":
                if not segment["context_json"]:
                    rows("""UPDATE direction SET cast_json=(SELECT json_group_array(id) FROM world_bible WHERE project_id=?)
                        WHERE id=?""",s["project_id"],segment["id"])
                return asyncio.run(director.storyboard(path,segment["id"],{**director.text_tools(path),**app.state.adapters}))
        if stage=="1B" and action=="run":
            if not s["storyboard_json"]:
                raise ValueError("缺少分镜，请回到分镜导演修改重跑，或在提示词页手动填写。")
            return asyncio.run(director.prompt(path,sid,plugins.registry(path,app.state.adapters)))
        if stage=="2" and action=="run":
            import quality,first_frame
            run=quality.begin(path,sid)
            return asyncio.run(first_frame.advance(path,run,plugins.registry(path,app.state.adapters)))
        if stage=="3" and action=="release":
            with connect(path) as db:
                if not db.execute("UPDATE jobs SET manual=1 WHERE shot_id=? AND stage=3 AND state='pending'",(sid,)).rowcount:
                    raise ValueError("尚无视频任务，请先选择合格首帧")
            return "queued"
        if stage=="4" and action=="run":
            import dubbing
            aid=casting.begin(path,sid)
            return asyncio.run(dubbing.advance(path,aid,plugins.registry(path,app.state.adapters)))
        if stage=="5":
            import composition
            if not workspace.status(path,settings(path))["ready"]:
                raise OSError("工作盘不可写或剩余空间不足")
            if action=="mix":
                import screening
                cid=plan(path,s,d,app.state.separator)
                result=composition.run(path,cid)
                if result=="passed":
                    row=composition.read(path,cid)
                    checks=rows("SELECT report FROM composition_checks WHERE composition=? ORDER BY attempt DESC LIMIT 1",cid)
                    if not asyncio.run(screening.grade(path,sid,"5",cid,dict(board=s["storyboard_json"],checks=checks),row["filename"])):
                        return "review"
                return result
            if action in ("confirm","retry_cleanup"):
                if action=="retry_cleanup":
                    if not s["final_id"]:
                        raise ValueError("尚未确认成片")
                    finalize(path,s,s["final_id"])
                else:
                    finalize(path,s,d.composition)
                return "locked"
        raise ValueError("步骤与操作不匹配")

    def playback(db,s,enabled):
        sid=s["id"]
        if enabled and (s["final_id"] or s["status"] in ("COMPOSED","SKIPPED")):
            raise HTTPException(409,"本镜头已结束")
        if enabled and s["status"]=="VIDEO_PENDING" and steps.options(db,sid,"3").get("pause_before_video"):
            db.execute("UPDATE jobs SET manual=1 WHERE shot_id=? AND stage=3 AND state='pending'",(sid,))
        if enabled and s["status"]=="PROMPT_PENDING" and not s["storyboard_json"] and steps.options(db,sid,"1A").get("enabled",True):
            # A previously skipped director was turned back on before playback.
            if db.execute("""UPDATE direction SET state='pending' WHERE reserved_shot=?
                    AND state='approved' AND NOT EXISTS(SELECT 1 FROM prompt_tasks WHERE shot=?)""",(sid,sid)).rowcount:
                db.execute("UPDATE shots SET status='STORYBOARD_PENDING' WHERE id=?",(sid,))
                steps.log(db,sid,"1A","补做缺失的分镜")
        automation.set_mode(db,sid,int(enabled))

    @app.put("/projects/{pid}/shots/{sid}/automatic")
    def automatic(pid:int,sid:int,enabled:bool):
        with story.transaction(path) as db:
            playback(db,current(db,pid,sid),enabled)
        return {"enabled":enabled}

    def episode(db,pid,eid):
        row=db.execute("""SELECT e.* FROM episodes e JOIN projects p ON p.id=e.project_id
            WHERE e.id=? AND p.id=? AND p.deleted_at IS NULL""",(eid,pid)).fetchone()
        if not row:
            raise HTTPException(404,"该项目没有这一集")
        return row

    @app.get("/projects/{pid}/episodes/{eid}/source")
    def source(pid:int,eid:str):
        with connect(path) as db:
            ep=episode(db,pid,eid)
            texts=[dict(r) for r in db.execute("""SELECT id,shot_no,input_source FROM shots
                WHERE project_id=? AND story_episode=? AND input_type='text' ORDER BY shot_no""",(pid,eid))]
            return dict(seq=ep["seq"],body=ep["body"],shots=texts)

    @app.put("/projects/{pid}/episodes/{eid}/automatic")
    def play_episode(pid:int,eid:str,enabled:bool):
        with story.transaction(path) as db:
            episode(db,pid,eid)
            shots=db.execute("""SELECT s.*,coalesce(a.mode,0) playing FROM shots s
                LEFT JOIN automation a ON a.shot=s.id WHERE s.project_id=? AND s.story_episode=?""",(pid,eid)).fetchall()
            changed=0
            for s in shots:
                if enabled and (s["playing"] or s["final_id"] or s["needs_review"] or
                    s["status"] in ("COMPOSED","SKIPPED") or s["status"].endswith("_REVIEW") or
                    db.execute("SELECT 1 FROM direction WHERE reserved_shot=? AND state IN ('approval','review')",(s["id"],)).fetchone()):
                    continue
                playback(db,s,enabled)
                changed+=1
            return dict(changed=changed,skipped=len(shots)-changed)

    app.state.auto_step=execute
    app.state.auto_watch=lambda: automation.watch(path,execute,Action)
    import review_agent
    review_agent.mount(app,path,current,locks,execute,Action)

    @app.post("/projects/{pid}/episodes/{eid}/assemble")
    def assemble(pid:int,eid:str):
        import composition
        require(pid,eid)
        cid=composition.plan_episode(path,eid)
        return dict(id=cid,state=composition.run(path,cid))
