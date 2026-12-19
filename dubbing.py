"""One replayable audition step at a time; speech adapters return registered workspace basenames."""
import asyncio
import fcntl
import json

import model_context
import casting
import media8
import story
from db import connect
from toolchain import canonical,dispatch


def next_take(r,d,passed,feedback):
    d.update(clips=[],feedback=feedback)
    if not passed and (r.get("unlimited") or d["round"]<r["ceiling"]):
        d["round"]+=1
        return "speak"
    d.update(take=d["take"]+1,round=1,feedback="")
    if d["take"]<=3:
        return "speak"
    return "ready" if d["best"] else "hold"


def heard(db,r,d,output):
    rating=casting.Rating.model_validate(output)
    asset=d["audio"]
    if d["best"] and not rating.winner:
        raise ValueError("音频对比必须明确选择 A 或 B")
    db.execute("""UPDATE asset_versions SET qc_score=NULL,hard_check_passed=?,qc_feedback_json=?
               WHERE id=?""",(not rating.hard_fault,canonical(output),asset))
    if not rating.hard_fault and (not d["best"] or rating.winner=="B"):
        d["best"]=dict(id=asset,audio=d["mix"])
        db.execute("UPDATE asset_versions SET is_best_so_far=0 WHERE shot_id=? AND asset_type='audio'",(r["shot"],))
        db.execute("UPDATE asset_versions SET is_best_so_far=1 WHERE id=?",(asset,))
    return next_take(r,d,not rating.hard_fault,rating.reason)


def record(db,r,d,output):
    step=r["phase"]
    if step=="proxy":
        d["videos"][d["index"]].update(output)
        return "review"
    if step=="review":
        return casting.judge(db,r,d,output)
    if step=="voice":
        d["voices"]=output
        return "speak"
    if step=="listen":
        return heard(db,r,d,output)
    label=f'A{d["take"]}'
    if "mix" in output:
        meta=canonical(dict(audition=r["id"],round=d["round"],sha256=output["sha256"],
                            generator=[clip["generator"] for clip in d["clips"] if clip.get("generator")]))
        d["audio"]=db.execute("""INSERT INTO asset_versions
            (shot_id,asset_type,version_no,variant_label,file_path,parent_id,sources_json)
            SELECT ?,'audio',coalesce(max(version_no),0)+1,?,?,?,? FROM asset_versions
            WHERE shot_id=? AND asset_type='audio'""",
            (r["shot"],label,output["mix"],r["main_video"],meta,r["shot"])).lastrowid
        d["mix"]=output["mix"]
        return "listen"
    i=len(d["clips"])
    db.execute("INSERT INTO audio_clips VALUES(?,?,?,?,?,?,?)",
               (r["id"],label,d["round"],i,output["filename"],output["duration_ms"],d["voices"][i]))
    if output["excess_ms"]>0:
        return next_take(r,d,False,f'line {i} too long by {output["excess_ms"]} ms')
    d["clips"].append(output)
    return "speak"


async def execute(path,r,d,tools):
    phase=r["phase"]
    if phase=="proxy":
        return await asyncio.to_thread(media8.proxy,path,d["videos"][d["index"]]["file"])
    if phase=="review":
        v=d["videos"][d["index"]]
        kind="vision"
        payload=dict(task="video_review",proxy=v["proxy"],duration_ms=v["duration_ms"],
                     dialogue=d["lines"],board=d["board"],schema=casting.VideoRating.model_json_schema(),
                     criteria=["identity","continuity","motion","artifacts","timing"])
    elif phase=="voice":
        with connect(path) as db:
            bindings=dict(db.execute("SELECT entity,voice FROM voice_bindings"))
        if any(line["speaker"] not in bindings for line in d["lines"]):
            return "voice_missing"
        return [bindings[line["speaker"]] for line in d["lines"]]
    elif phase=="speak":
        with connect(path) as db:
            windows=casting.timeline(db,r["id"],r["main_video"])
        i=len(d["clips"])
        if i==len(windows):
            name,digest=await asyncio.to_thread(media8.mix,path,d["clips"],windows,d["duration_ms"])
            return dict(mix=name,sha256=digest)
        kind="tts"
        line=windows[i]
        budget=line["end_ms"]-line["start_ms"]
        payload=dict(text=line["text"],emotion=line["emotion"],voice=d["voices"][i],
                     target_ms=budget,take=d["take"],round=d["round"],feedback=d["feedback"])
    else:
        kind="listening"
        payload=dict(task="listen",audio=d["mix"],dialogue=d["lines"],voices=d["voices"],
                     criteria=["voice","pronunciation","emotion","timing","distortion"],
                     schema=casting.Rating.model_json_schema())
    if phase in ("review","listen"):
        with connect(path) as db:
            prior=d.get("video_best") if phase=="review" else d.get("best")
            if prior:
                if phase=="review":
                    payload["opponent"]={k:prior[k] for k in ("file","proxy","duration_ms")}
                else:
                    file=db.execute("SELECT file_path FROM asset_versions WHERE id=? AND shot_id=? AND hard_check_passed=1",
                                    (prior["id"],r["shot"])).fetchone()
                    if not file:
                        raise ValueError("无法核实上一轮配音，请重新选秀")
                    payload["opponent"]={"audio":file[0]}
                payload["instruction"]="前一份是 A，后一份是 B。逐项比较并给出 winner 为 A 或 B，说明依据。hard_fault 和时间窗只针对 B。"
            else:
                payload["instruction"]="只有候选 B，检查硬伤，winner 留空。"
            actual=model_context.actual(db,r["shot"],v["id"] if phase=="review" else d["audio"])
        if actual:
            payload["generator"]=actual
    if d.get("review_instruction"):
        payload["review_instruction"]=d["review_instruction"]
        if kind=="tts":
            payload["feedback"]=d["review_instruction"]+" "+payload["feedback"]
    key=f'audition/{r["id"]}/{r["revision"]}'
    name=v["file"] if phase=="review" else payload.get("audio")
    result=await dispatch(path,kind,key,payload,tools,review_shot=r["shot"],review_file=name)
    if result.state!="submitted":
        return result.state
    if kind=="tts":
        duration=(await asyncio.to_thread(media8.probe,result.receipt,"a"))["ms"]
        with connect(path) as db:
            hints,_=model_context.read(db,kind,key)
        return dict(filename=result.receipt,duration_ms=duration,excess_ms=duration-budget,generator=hints)
    return json.loads(result.receipt)


async def advance(path,aid,tools):
    with path.with_suffix(".db.audition.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return "busy"
        r,d=casting.read(path,aid)
        if r["needs_review"]:
            return "blocked"
        if r["phase"] in ("hold","ready"):
            return r["phase"]
        try:
            output=await execute(path,r,d,tools)
        except json.JSONDecodeError as exc:
            with connect(path) as db:
                import responses_studio
                responses_studio.invalid(db,r["shot"],"4",r["revision"],exc,exc.doc)
            output={}
        if isinstance(output,str):
            return output
        with story.transaction(path) as db:
            if not db.execute("""SELECT 1 FROM auditions a JOIN shots s ON s.id=a.shot
                WHERE a.id=? AND a.revision=? AND s.needs_review=0""",(aid,r["revision"])).fetchone():
                return "stale"
            try:
                import steps
                r["unlimited"]=not steps.limited(db,r["shot"],"4")
                r["ceiling"]=steps.options(db,r["shot"],"4").get("max_qc_rounds",r["ceiling"])
                phase=record(db,r,d,output)
                d["attempt"]=0
            except ValueError as exc:
                if r["phase"] not in ("review","listen"):
                    raise
                d["attempt"]+=1
                import responses_studio
                output={"invalid":responses_studio.invalid(db,r["shot"],"4",r["revision"],exc,output)}
                phase="hold" if d["attempt"]>=3 else r["phase"]
            if phase=="ready" and d["best"]:
                casting.select(db,r["shot"],"audio",d["best"]["id"])
            db.execute("INSERT INTO audition_events VALUES(?,?,?,?)",
                       (aid,r["revision"],r["phase"],canonical(output)))
            db.execute("""UPDATE auditions SET phase=?,revision=revision+1,main_video=?,
                       data=?,updated_at=unixepoch() WHERE id=?""",(phase,r["main_video"],canonical(d),aid))
            state={"hold":"AUDITION_REVIEW","ready":"COMPOSE_PENDING","review":"VIDEO_REVIEW_PENDING",
                   "proxy":"VIDEO_REVIEW_PENDING"}.get(phase,"AUDIO_PENDING")
            db.execute("UPDATE shots SET status=?,updated_at=unixepoch() WHERE id=?",(state,r["shot"]))
            return phase
