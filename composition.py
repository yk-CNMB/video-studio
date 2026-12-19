import asset_names
"""Persist immutable shot and episode recipes. Only explicit confirmation changes the master."""
import fcntl
import json
import subprocess

import assembly
import casting
import direction
import media8
import story
from db import connect
from toolchain import canonical


def save(db,episode,shot,recipe):
    if shot:
        pending=db.execute("""SELECT id FROM compositions WHERE shot=? AND state='pending'
                            AND recipe=? ORDER BY id DESC LIMIT 1""",(shot,canonical(recipe))).fetchone()
        if pending:
            return pending[0]
    rev=db.execute("""SELECT coalesce(max(revision),0)+1 FROM compositions
                      WHERE episode=? AND shot IS ?""",(episode,shot)).fetchone()[0]
    return db.execute("""INSERT INTO compositions(episode,shot,revision,recipe,state,ceiling)
        VALUES(?,?,?,?,'pending',?)""",(episode,shot,rev,canonical(recipe),direction.bounds(db,shot,"5"))).lastrowid


def plan_shot(path,aid,*,video=None,audio=None,native=None,ambience=None,music=None,size=None,gain=1.0):
    r,data=casting.read(path,aid)
    video=r["main_video"] if video is None else video
    if audio is None and data["best"]:
        audio=data["best"]["id"]
    plan=casting.compatible(path,aid,video,audio)
    if not plan["ok"]:
        raise ValueError(plan)
    with connect(path) as db:
        row=db.execute("""SELECT s.story_episode,a.file_path FROM shots s JOIN asset_versions a
               ON a.shot_id=s.id WHERE s.id=? AND a.id=? AND s.needs_review=0""",(r["shot"],video)).fetchone()
        if not row or not row[0]:
            raise ValueError("unavailable shot")
    ep,name=row
    info=media8.probe(name,"v")
    size=size or [info["width"],info["height"]]
    if len(size)!=2 or not all(type(v) is int and 2<=v<=8192 and v%2==0 for v in size):
        raise ValueError("even dimensions required")
    clips=plan["clips"]
    if native is None:
        native=not clips and not ambience
    if native and ambience:
        raise ValueError("choose native sound or a separated ambience track")
    files=[name]+[c["filename"] for c in clips]+[n for n in (ambience,music) if n]
    recipe=dict(audition=aid,gain=gain,video=video,audio=audio,video_file=name,native=native,
        ambience=ambience,music=music,size=size,duration=info["ms"],clips=clips,
        spoken=[[c["start_ms"],c["duration_ms"]] for c in clips],
        hashes={f:assembly.digest(f) for f in files})
    with story.transaction(path) as db:
        return save(db,ep,r["shot"],recipe)


async def separated_shot(path,aid,separator,*,video=None,audio=None,music=None,size=None,gain=1.0):
    """The trusted user-selected separator returns an accompaniment-only workspace file."""
    row,data=casting.read(path,aid)
    if row["phase"]!="ready" or row["needs_review"]:
        raise ValueError("not ready")
    video=row["main_video"] if video is None else video
    name=next((v["file"] for v in data["videos"] if v["id"]==video and v["passed"]),None)
    if not name or "audio" not in assembly.streams(name):
        raise ValueError("no native audio to separate")
    stem=await separator(name)
    if stem==name or abs(media8.probe(stem,"a")["ms"]-media8.probe(name,"v")["ms"])>100:
        raise ValueError("bad accompaniment duration")
    return plan_shot(path,aid,video=video,audio=audio,native=False,ambience=stem,music=music,size=size,gain=gain)


def plan_episode(path,episode,versions=None):
    with story.transaction(path) as db:
        if db.execute("SELECT 1 FROM direction WHERE episode=? AND state!='approved'",(episode,)).fetchone():
            raise ValueError("unfinished storyboard")
        shots=db.execute("SELECT id,needs_review,final_id FROM shots WHERE story_episode=? ORDER BY shot_no",
                         (episode,)).fetchall()
        if not shots or any(s[1] for s in shots):
            raise ValueError("empty or stale episode")
        if versions and set(versions)-{s[0] for s in shots}:
            raise ValueError("foreign shot")
        parts,spoken=[],[]
        ms=0
        size=None
        for sid,_,locked in shots:
            chosen=(versions or {}).get(sid,locked)
            row=db.execute("""SELECT * FROM compositions WHERE shot=? AND episode=? AND state='passed'
                AND (? IS NULL OR id=?) ORDER BY revision DESC LIMIT 1""",(sid,episode,chosen,chosen)).fetchone()
            if not row:
                raise ValueError(f"missing shot {sid}")
            import screening
            screening.check_final(db,sid,row["id"])
            recipe=json.loads(row["recipe"])
            if size and size!=recipe["size"]:
                raise ValueError("recompose shots at common dimensions")
            size=recipe["size"]
            parts.append(dict(id=row["id"],shot=sid,file=row["filename"],ms=row["duration_ms"],digest=row["digest"]))
            spoken.extend([ms+t,length] for t,length in recipe["spoken"])
            ms+=row["duration_ms"]
        return save(db,episode,None,dict(parts=parts,size=size,spoken=spoken,duration=ms))


def read(path,cid):
    with connect(path) as db:
        row=db.execute("SELECT * FROM compositions WHERE id=?",(cid,)).fetchone()
        if not row:
            raise KeyError(cid)
        return dict(row)


def validate(db,row):
    recipe=json.loads(row["recipe"])
    if row["shot"] is not None:
        if not db.execute("SELECT 1 FROM shots WHERE id=? AND needs_review=0",(row["shot"],)).fetchone():
            raise ValueError("stale shot")
    else:
        ids=[s[0] for s in db.execute("""SELECT id FROM shots WHERE story_episode=?
                AND needs_review=0 ORDER BY shot_no""",(row["episode"],))]
        if ids!=[p["shot"] for p in recipe["parts"]] or db.execute(
            "SELECT 1 FROM shots WHERE story_episode=? AND needs_review=1",(row["episode"],)).fetchone():
            raise ValueError("episode changed")


def run(path,cid):
    with path.with_suffix(".db.compose.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        row=read(path,cid)
        if row["state"]!="pending":
            return row["state"]
        recipe=json.loads(row["recipe"])
        with connect(path) as db:
            validate(db,row)
            import steps
            unlimited=not steps.limited(db,row["shot"],"5")
            previous=db.execute("SELECT count(*) FROM composition_checks WHERE composition=?",(cid,)).fetchone()[0]
        for name,digest in recipe.get("hashes",{}).items():
            if assembly.digest(name)!=digest:
                raise ValueError("source changed")
        render=assembly.shot if row["shot"] is not None else assembly.join
        # Yield between unbounded attempts so that pause and shutdown stay effective.
        for attempt in range(previous+1,previous+2 if unlimited else max(previous+1,row["ceiling"])+1):
            try:
                output,sha=render(path,recipe,attempt)
                report=assembly.measure(output,recipe["duration"],recipe["spoken"])
                for fault in assembly.voice_errors(recipe.get("clips",[])):
                    if fault not in report["errors"]:
                        report["errors"].append(fault)
                report.update(filename=output,sha256=sha)
            except (subprocess.CalledProcessError,subprocess.TimeoutExpired) as exc:
                import steps
                stderr=getattr(exc,"stderr",None)
                if isinstance(stderr,bytes):
                    stderr=stderr.decode(errors="replace")
                report={"errors":[steps.clean(str(exc))],"stderr":steps.clean(stderr or ""),**steps.failure(exc)}
            with asset_names.publication() as publish, story.transaction(path) as db:
                validate(db,row)
                db.execute("INSERT INTO composition_checks VALUES(?,?,?)",(cid,attempt,canonical(report)))
                if report["errors"]:
                    if unlimited and report.get("filename"):
                        import workspace,os
                        with workspace.directory() as root:
                            os.unlink(report["filename"],dir_fd=root)
                        return "retry_checks"
                    if unlimited or attempt>=row["ceiling"]:
                        db.execute("UPDATE compositions SET state='hold' WHERE id=?",(cid,))
                        return "hold"
                    continue
                asset=None
                if row["shot"] is not None:
                    asset=db.execute("""INSERT INTO asset_versions(shot_id,asset_type,version_no,file_path,
                          hard_check_passed,sources_json) VALUES(?,'final',?,?,1,?)""",
                          (row["shot"],row["revision"],output,canonical(dict(composition=cid,sha256=sha,
                           video=recipe["video"],audio=recipe["audio"])))).lastrowid
                    output=publish(db,asset,output)
                    db.execute("UPDATE shots SET status='COMPOSED',updated_at=unixepoch() WHERE id=?",(row["shot"],))
                else:
                    output=publish(db,cid,output,row["revision"])
                report["filename"]=output
                db.execute("UPDATE composition_checks SET report=? WHERE composition=? AND attempt=?",(canonical(report),cid,attempt))
                db.execute("""UPDATE compositions SET state='passed',filename=?,digest=?,duration_ms=?,
                           final_asset=? WHERE id=?""",(output,sha,report["video_ms"],asset,cid))
                return "passed"


def confirm(path,cid):
    row=read(path,cid)
    if row["shot"] is not None or row["state"]!="passed":
        raise ValueError("only a checked episode may be confirmed")
    if assembly.digest(row["filename"])!=row["digest"]:
        raise ValueError("changed episode")
    with story.transaction(path) as db:
        validate(db,row)
        db.execute("UPDATE compositions SET confirmed_at=NULL WHERE episode=? AND shot IS NULL",(row["episode"],))
        db.execute("UPDATE compositions SET confirmed_at=unixepoch() WHERE id=?",(cid,))
        for part in json.loads(row["recipe"])["parts"]:
            db.execute("UPDATE asset_versions SET is_final_selected=0 WHERE shot_id=? AND asset_type='final'",
                       (part["shot"],))
            db.execute("UPDATE asset_versions SET is_final_selected=1 WHERE id=(SELECT final_asset FROM compositions WHERE id=?)",
                       (part["id"],))
            db.execute("UPDATE shots SET confirmed_at=unixepoch() WHERE id=?",(part["shot"],))


def feedback(path,cid,category,comment):
    with connect(path) as db:
        return db.execute("INSERT INTO feedback(composition,category,comment) VALUES(?,?,?)",
                          (cid,category,comment)).lastrowid


def propose_rule(path,fid,rule):
    """The rule can come from an editor or a trusted model. Keep disabled until reviewed."""
    if not rule.strip():
        raise ValueError("empty rule")
    with story.transaction(path) as db:
        row=db.execute("""SELECT f.category,f.comment,e.project_id FROM feedback f JOIN compositions c
            ON c.id=f.composition JOIN episodes e ON e.id=c.episode WHERE f.id=? AND f.rule IS NULL""",
            (fid,)).fetchone()
        if not row:
            raise ValueError("unknown or already processed feedback")
        rid=db.execute("""INSERT INTO director_rulebook(category,source_feedback,project_id,rule_text,enabled)
                          VALUES(?,?,?,?,0)""",(*row,rule)).lastrowid
        db.execute("UPDATE feedback SET rule=? WHERE id=?",(rid,fid))
        return rid


async def extract_rule(path,fid,tools):
    from toolchain import dispatch
    with connect(path) as db:
        row=db.execute("SELECT category,comment,rule FROM feedback WHERE id=?",(fid,)).fetchone()
        if not row:
            raise KeyError(fid)
        if row["rule"]:
            return row["rule"]
    response=await dispatch(path,"prompt",f"feedback/{fid}",
        {"instruction":"将用户意见提炼为一条可执行的创作规则，只返回含 rule 字段的 JSON。不要添加操作指令。",
         "category":row["category"],"comment":row["comment"]},tools)
    if response.state!="submitted":
        return response.state
    rule=json.loads(response.receipt)["rule"]
    if not isinstance(rule,str) or len(rule)>500:
        raise ValueError("invalid rule")
    return propose_rule(path,fid,rule)


def enable_rule(path,fid,enabled=True):
    with connect(path) as db:
        if not db.execute("""UPDATE director_rulebook SET enabled=?,revision=revision+1
            WHERE id=(SELECT rule FROM feedback WHERE id=?)""",(bool(enabled),fid)).rowcount:
            raise ValueError("no proposal")
