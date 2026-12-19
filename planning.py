"""Lossless chapter, scene and beat segmentation. No network or model required."""
import json
import re
from uuid import uuid4
from typing import Literal
from pydantic import BaseModel,Field
import direction,steps,story


class Pace(BaseModel):
    seconds:int=Field(6,ge=2,le=30)
    minutes:int=Field(0,ge=0,le=60)
    density:Literal["detail","normal","compact"]="normal"
    dialogue:Literal["保留对白","精简对白","少对白"]="保留对白"
    narration:int=Field(20,ge=0,le=100)
    freedom:Literal["忠于原文","适度改编","自由改编"]="忠于原文"


def beats(text,pace):
    # One short sentence per shot by default. Keep quotation marks with their text.
    limit=max(12,pace.seconds*{"detail":4,"normal":8,"compact":16}[pace.density])
    units=[]
    for m in re.finditer(r'[^。！？!?；;\n…]+[。！？!?；;…]*[”’」』"]*|[。！？!?；;…]+',text):
        sentence=m[0].strip()
        if not sentence:
            continue
        chunks=re.split(r"(?<=[，,：:、])",sentence) if len(sentence)>limit else [sentence]
        buf=""
        for chunk in chunks:
            if len(buf)+len(chunk)>limit and buf:
                units.append(buf)
                buf=""
            while len(chunk)>limit:
                units.append(chunk[:limit])
                chunk=chunk[limit:]
            buf+=chunk
        if buf:
            units.append(buf)
    if pace.density=="compact":
        packed=[]
        for unit in units:
            if packed and len(packed[-1])+len(unit)<limit:
                packed[-1]+=unit
            else:
                packed.append(unit)
        return packed
    return units


def episodes(text,pace):
    text=text.strip().replace("\r\n","\n").replace("\r","\n")
    if not text:
        raise ValueError("请输入小说正文")
    cuts=sorted({0,len(text),*(m.start() for m in story.HEADING.finditer(text))})
    capacity=pace.minutes*60//pace.seconds if pace.minutes else 0
    for a,b in zip(cuts,cuts[1:]):
        chapter=text[a:b].strip()
        if not chapter:
            continue
        title=chapter.splitlines()[0][:80]
        body=chapter
        if story.HEADING.match(chapter) and "\n" in chapter:
            body=chapter.split("\n",1)[1].strip()
        scene=0
        items=[]
        for part in re.split(r"\n\s*\n|(?=翌日|次日|与此同时|几小时后|另一边|场景[一二三四五六七八九十\d]+[：:])",body):
            units=beats(part,pace)
            if not units:
                continue
            scene+=1
            for number,unit in enumerate(units,1):
                items.append((scene,number,unit))
        if not items:
            raise ValueError("章节缺少可制作的正文")
        length=capacity or len(items)
        for start in range(0,len(items),length):
            yield title+(f" · {start//length+1}" if len(items)>length else ""),items[start:start+length]


def preview(text,pace):
    result=[]
    count=0
    for title,shots in episodes(text,pace):
        count+=len(shots)
        if len(result)<40:
            result.append(dict(title=title,count=len(shots),shots=shots[:12]))
    return dict(count=count,seconds=count*pace.seconds,episodes=result)


def insert(db,eid,items,pace,config,batch=None):
    first=None
    for scene,beat,unit in items:
        sid=steps.inject(db,eid,unit,config)
        first=first or sid
        db.execute("INSERT INTO shot_plans VALUES(?,?,?,?,?)",
                   (sid,scene,beat,pace.seconds*1000,json.dumps(dict(**pace.model_dump(),batch=batch or eid),ensure_ascii=False)))
    return first


def append(db,pid,text,pace,config):
    seq=db.execute("SELECT coalesce(max(seq),0) FROM episodes WHERE project_id=?",(pid,)).fetchone()[0]
    first=None
    batch=uuid4().hex
    for title,items in episodes(text,pace):
        seq+=1
        eid=uuid4().hex
        body="\n".join(x[2] for x in items)
        db.execute("INSERT INTO episodes VALUES(?,?,?,?,?,?)",(eid,pid,seq,title,body,body[:160]))
        sid=insert(db,eid,items,pace,config,batch)
        first=first or dict(eid=eid,sid=sid)
    return first


def context(db,sid):
    row=db.execute("""SELECT p.*,s.story_episode,s.shot_no FROM shots s LEFT JOIN shot_plans p
         ON s.id=p.shot WHERE s.id=?""",(sid,)).fetchone()
    info={}
    if row and row["brief"]:
        info.update(json.loads(row["brief"]),scene=row["scene"],beat=row["beat"],goal_ms=row["goal_ms"])
    batch=info.pop("batch",None)
    if row:
        prev=db.execute("""SELECT s.id,c.notes,p.scene FROM shots s LEFT JOIN continuity c ON c.shot=s.id
          LEFT JOIN shot_plans p ON p.shot=s.id WHERE story_episode=? AND shot_no<? ORDER BY shot_no DESC LIMIT 1""",
          (row["story_episode"],row["shot_no"])).fetchone()
        across=False
        if not prev and batch:
            prev=db.execute("""SELECT s.id,c.notes,p.scene FROM episodes cur JOIN episodes e
                ON e.project_id=cur.project_id AND e.seq=cur.seq-1 JOIN shots s ON s.story_episode=e.id
                JOIN shot_plans p ON p.shot=s.id LEFT JOIN continuity c ON c.shot=s.id
                WHERE cur.id=? AND json_extract(p.brief,'$.batch')=? ORDER BY s.shot_no DESC LIMIT 1""",
                (row["story_episode"],batch)).fetchone()
            across=bool(prev)
        if prev:
            info.update(previous_notes=prev["notes"] or "",scene_change=across or prev["scene"]!=row["scene"])
    return info
