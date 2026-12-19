"""Reconstruct the exact timeline of an episode version, including past takes."""
import json
from fastapi import HTTPException,Response
from db import connect


def clock(ms):
    minutes,ms=divmod(ms,60000)
    hours,minutes=divmod(minutes,60)
    return f"{hours:02}:{minutes:02}:{ms//1000:02},{ms%1000:03}"


def timeline(db,master):
    start=0
    cuts=[]
    subs=[]
    for part in json.loads(master["recipe"])["parts"]:
        row=db.execute("""SELECT c.recipe,c.revision,s.shot_no,s.prompt_json
            FROM compositions c JOIN shots s ON s.id=c.shot WHERE c.id=? AND c.shot=? AND c.episode=?""",
            (part["id"],part["shot"],master["episode"])).fetchone()
        if not row:
            raise ValueError("整集包含不匹配的镜头")
        spec=json.loads(row["recipe"])
        end=start+part["ms"]
        cut=dict(shot=part["shot"],number=row["shot_no"],revision=row["revision"],start=start,end=end,
                 video=spec.get("video"),audio=spec.get("audio"),composition=part["id"])
        cuts.append(cut)
        if spec.get("audition") and spec.get("video"):
            for line in db.execute("""SELECT start_ms,end_ms,text FROM dialogue_segments
                WHERE audition=? AND video=? ORDER BY ordinal""",(spec["audition"],spec["video"])):
                a,b=start+line[0],min(end,start+line[1])
                if a<b:
                    subs.append(f"{len(subs)+1}\n{clock(a)} --> {clock(b)}\n"+' '.join(line[2].splitlines())+"\n")
        start=end
    return cuts,"\n".join(subs)


def install(app,path,rows):
    def checked(pid,cid):
        with connect(path) as db:
            row=db.execute("""SELECT c.* FROM compositions c JOIN episodes e ON e.id=c.episode
                JOIN projects p ON p.id=e.project_id WHERE p.id=? AND p.deleted_at IS NULL
                AND c.id=? AND c.shot IS NULL AND c.state='passed'""",(pid,cid)).fetchone()
            if not row:
                raise HTTPException(404,"找不到本项目的合格整集")
            return dict(row)

    @app.get("/projects/{pid}/library")
    def library(pid:int):
        return rows("""SELECT c.id,c.revision,c.duration_ms,c.confirmed_at,c.state,e.title,e.seq,c.episode
            FROM compositions c JOIN episodes e ON c.episode=e.id JOIN projects p ON p.id=e.project_id
            WHERE e.project_id=? AND p.deleted_at IS NULL AND c.shot IS NULL ORDER BY e.seq,c.revision DESC""",pid)

    @app.get("/projects/{pid}/library/{cid}")
    def details(pid:int,cid:int):
        master=checked(pid,cid)
        with connect(path) as db:
            cuts,subs=timeline(db,master)
        return dict(cuts=cuts,subtitles=bool(subs),digest=master["digest"])

    @app.get("/projects/{pid}/library/{cid}/subtitles")
    def captions(pid:int,cid:int):
        master=checked(pid,cid)
        with connect(path) as db:
            _,subs=timeline(db,master)
        if not subs:
            raise HTTPException(404,"本版没有台词时间轴")
        return Response(subs,media_type="application/x-subrip",headers={
            "Content-Disposition":f'attachment; filename="episode-{cid}.srt"'})

    @app.post("/projects/{pid}/library/{cid}/confirm")
    def confirm(pid:int,cid:int):
        checked(pid,cid)
        import composition
        composition.confirm(path,cid)
        return dict(id=cid)
