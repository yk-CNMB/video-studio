"""Persist M8 video selection and timing independently for each take."""
import json
from typing import Annotated,Literal

from pydantic import Field

import direction
import story
from db import connect
from toolchain import canonical


class Window(direction.Schema):
    start_ms: Annotated[int,Field(ge=0)]
    end_ms: Annotated[int,Field(gt=0)]


class Rating(direction.Schema):
    winner: Literal["A","B"] | None=None
    hard_fault: bool
    reason: direction.Text


class VideoRating(Rating):
    windows: list[Window]


def voice(path,entity,voice_id):
    with connect(path) as db:
        db.execute("""INSERT INTO voice_bindings(entity,voice) VALUES (?,?)
                      ON CONFLICT(entity) DO UPDATE SET voice=excluded.voice""",(entity,voice_id))


def begin(path,shot,*,dialogue=None,connection=None,review_instruction=""):
    with story.transaction(path,connection) as db:
        old=db.execute("SELECT id FROM auditions WHERE shot=? AND archived=0",(shot,)).fetchone()
        if old:
            return old[0]
        s=db.execute("""SELECT * FROM shots WHERE id=? AND status='VIDEO_REVIEW_PENDING'
                        AND needs_review=0""",(shot,)).fetchone()
        if not s:
            raise ValueError("shot not ready")
        board=json.loads(s["storyboard_json"] or "{}")
        batch=None
        if s["input_type"]=="video":
            rows=db.execute("""SELECT id,file_path FROM asset_versions WHERE shot_id=?
                AND asset_type='video' AND version_no=1 AND cleanup_status='kept'""",(shot,)).fetchall()
            if len(rows)!=1:
                raise ValueError("import unavailable")
        else:
            batch=db.execute("""SELECT b.id FROM video_batches b JOIN asset_versions a ON a.id=b.frame
                WHERE b.shot=? AND a.is_final_selected=1""",(shot,)).fetchone()
            if not batch:
                raise ValueError("no batch")
            batch=batch[0]
            rows=db.execute("""SELECT a.id,a.file_path FROM video_variants v JOIN asset_versions a ON a.id=v.asset
                WHERE v.batch=? AND a.asset_type='video' AND a.shot_id=? AND a.cleanup_status='kept'
                ORDER BY v.label""",(batch,shot)).fetchall()
            if len(rows)!=3:
                raise ValueError("incomplete batch")
        lines=board.get("dialogue",[]) if dialogue is None else dialogue
        lines=[direction.Line.model_validate(line).model_dump() for line in lines]
        for line in lines:
            if not db.execute("""SELECT 1 FROM episodes e JOIN world_bible b ON b.project_id=e.project_id
                                 WHERE e.id=? AND b.id=?""",(s["story_episode"],line["speaker"])).fetchone():
                raise ValueError("speaker outside project")
        data=dict(review_instruction=review_instruction,videos=[dict(id=r[0],file=r[1]) for r in rows],board=board,lines=lines,
                  index=0,attempt=0,take=1,round=1,clips=[],feedback="",best=None)
        return db.execute("INSERT INTO auditions(shot,batch,phase,ceiling,data) VALUES(?,?,'proxy',?,?)",
                          (shot,batch,direction.bounds(db,shot,"4"),canonical(data))).lastrowid


def read(path,aid):
    with connect(path) as db:
        row=db.execute("""SELECT a.*,s.needs_review FROM auditions a JOIN shots s ON s.id=a.shot
                       WHERE a.id=?""",(aid,)).fetchone()
        if not row:
            raise KeyError(aid)
        return dict(row),json.loads(row["data"])


def select(db,shot,kind,asset):
    db.execute("""UPDATE asset_versions SET is_final_selected=0,is_best_so_far=0
               WHERE shot_id=? AND asset_type=?""",(shot,kind))
    if not db.execute("""UPDATE asset_versions SET is_final_selected=1,is_best_so_far=1
           WHERE id=? AND shot_id=? AND asset_type=? AND cleanup_status='kept'
           AND hard_check_passed""",(asset,shot,kind)).rowcount:
        raise ValueError("invalid selection")


def timeline(db,aid,video):
    return [dict(row) for row in db.execute("""SELECT * FROM dialogue_segments
            WHERE audition=? AND video=? ORDER BY ordinal""",(aid,video))]


def judge(db,r,d,output):
    video=d["videos"][d["index"]]
    report=VideoRating.model_validate(output)
    prior=d.get("video_best")
    if prior and not report.winner:
        raise ValueError("视频对比必须明确选择 A 或 B")
    if len(report.windows)!=len(d["lines"]):
        raise ValueError("expected one timestamp window per line")
    end=0
    for window in report.windows:
        if not end<=window.start_ms<window.end_ms<=video["duration_ms"]:
            raise ValueError("invalid or overlapping timing")
        end=window.end_ms
    for i,(line,w) in enumerate(zip(d["lines"],report.windows)):
        db.execute("INSERT INTO dialogue_segments VALUES(?,?,?,?,?,?,?,?)",
                   (r["id"],video["id"],i,line["speaker"],line["text"],line["emotion"],w.start_ms,w.end_ms))
    db.execute("""UPDATE asset_versions SET qc_score=NULL,hard_check_passed=?,qc_feedback_json=?
                   WHERE id=?""",(not report.hard_fault,canonical(output),video["id"]))
    video["passed"]=not report.hard_fault
    if video["passed"] and (not prior or report.winner=="B"):
        d["video_best"]=video
    d["index"]+=1
    if d["index"]<len(d["videos"]):
        return "proxy"
    best=d.get("video_best")
    if not best:
        return "hold"
    r["main_video"]=best["id"]
    select(db,r["shot"],"video",best["id"])
    d["duration_ms"]=best["duration_ms"]
    return "voice" if d["lines"] else "ready"


def compatible(path,aid,video,audio=None):
    r,d=read(path,aid)
    if r["phase"]!="ready" or r["needs_review"]:
        return {"ok":False,"reason":"not ready"}
    with connect(path) as db:
        def available(asset,kind):
            return db.execute("""SELECT * FROM asset_versions WHERE id=? AND shot_id=? AND asset_type=?
                AND hard_check_passed=1 AND cleanup_status='kept'""",
                (asset,r["shot"],kind)).fetchone()
        if not any(v["id"]==video for v in d["videos"]) or not available(video,"video"):
            return {"ok":False,"reason":"invalid video"}
        if not d["lines"]:
            return {"ok":audio is None,"clips":[]}
        take=available(audio,"audio")
        if not take:
            return {"ok":False,"reason":"invalid audio"}
        meta=json.loads(take["sources_json"])
        if meta.get("audition")!=aid:
            return {"ok":False,"reason":"foreign take"}
        windows=timeline(db,aid,video)
        clips=db.execute("""SELECT * FROM audio_clips WHERE audition=? AND label=? AND round=?
                         ORDER BY ordinal""",(aid,take["variant_label"],meta["round"])).fetchall()
        if len(clips)!=len(windows) or len(clips)!=len(d["lines"]):
            return {"ok":False,"reason":"missing lines"}
        plan=[]
        for clip,line in zip(clips,windows):
            excess=clip["duration_ms"]-(line["end_ms"]-line["start_ms"])
            if excess>0:
                return {"ok":False,"reason":"overrun","line":line["ordinal"],"excess_ms":excess}
            plan.append(dict(filename=clip["filename"],start_ms=line["start_ms"],duration_ms=clip["duration_ms"]))
        return {"ok":True,"clips":plan}
