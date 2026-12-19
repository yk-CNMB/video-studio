"""Persist one validated storyboard per segment, then one clean prompt per shot."""
import json
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

import story
import toolchain
from db import connect
from toolchain import canonical

Text = Annotated[str, Field(min_length=1,max_length=4000)]
Millis = Annotated[int, Field(ge=0,le=120000)]


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid",strict=True,str_strip_whitespace=True,allow_inf_nan=False)


class Line(Schema):
    speaker: int
    text: Text
    emotion: Text
    start_ms: Millis
    speech_ms: Annotated[int,Field(gt=0,le=120000)]


class Change(Schema):
    entity: int
    state: Text


class Shot(Schema):
    motion_prompt:str=Field(default="",max_length=4000,description="根据视频模型组织动作、节奏和镜头运动，保留原始 action 与 camera。")
    continuity: str = Field(default="",max_length=1800,description="本镜结束时可见的状态，供下一镜衔接。用中文明确写出位置、视线、动作落点、服装、道具和光线，未知信息不编造。")
    framing: Text
    camera: Text
    action: Text
    lighting: Text
    transition: Text
    cast: list[int]
    duration_ms: Annotated[int,Field(gt=0,le=120000)]
    action_ms: Millis
    dialogue: list[Line]
    changes: list[Change]

    @model_validator(mode="after")
    def budget(self):
        stop = 0
        for line in self.dialogue:
            if line.speaker not in self.cast or line.start_ms < stop:
                raise ValueError("invalid speaker or overlapping dialogue")
            stop = line.start_ms + line.speech_ms
        if max(stop,self.action_ms)>self.duration_ms:
            raise ValueError("shot too short")
        ids = [change.entity for change in self.changes]
        if len(set(ids))!=len(ids) or set(ids)-set(self.cast):
            raise ValueError("invalid entity update")
        if not self.continuity:
            # Older adapters and already stored drafts may omit the new field.
            changes="；".join(c.state for c in self.changes)
            self.continuity="；".join(filter(None,[self.action,changes,self.lighting,self.transition]))[:1800]
        return self


class Board(Schema):
    shots: list[Shot] = Field(min_length=1,max_length=32)


class Lora(Schema):
    name: Text
    weight: float = Field(ge=-2,le=2)


class Reference(Schema):
    id: int
    weight: float = Field(ge=0,le=2)


class Wording(Schema):
    positive: Text
    negative: str=Field(default="",max_length=4000)


class Prompt(Wording):
    description: str=Field(default="",max_length=4000,description="不含模型专属语法的通用画面描述")
    loras: list[Lora]
    references: list[Reference]


def split(text,limit):
    if limit < 1:
        raise ValueError("positive segment size required")
    start = 0
    while start < len(text):
        end = min(start+limit,len(text))
        if end<len(text):
            boundary = max(text.rfind(c,start+limit//2,end) for c in "。！？.!?\n")
            if boundary>=start:
                end = boundary+1
        yield text[start:end]
        start = end


def prepare(path,episode,cast=None,preset=None,limit=1200):
    with story.transaction(path) as db:
        ep = db.execute("SELECT project_id,body FROM episodes WHERE id=?",(episode,)).fetchone()
        if not ep:
            raise ValueError("missing episode")
        if cast is None:
            cast = [r[0] for r in db.execute("SELECT id FROM world_bible WHERE project_id=? ORDER BY id",(ep[0],))]
        cast = list(dict.fromkeys(cast))
        story.context(db,episode,1,cast)
        old = db.execute("SELECT * FROM direction WHERE episode=? ORDER BY part",(episode,)).fetchall()
        parts = list(split(ep[1],limit))
        spec = (canonical(cast),*(preset or (None,None)))
        if old:
            if [(r["excerpt"],r["cast_json"],r["preset"],r["preset_revision"]) for r in old] != [
                    (s,*spec) for s in parts]:
                raise ValueError("episode already planned with different inputs")
            return [r["id"] for r in old]
        return [db.execute("""INSERT INTO direction(episode,part,excerpt,cast_json,preset,preset_revision)
                VALUES (?,?,?,?,?,?)""",(episode,i,s,*spec)).lastrowid for i,s in enumerate(parts,1)]


def bounds(db,shot=None,stage=None):
    if shot and stage:
        import steps
        custom=steps.options(db,shot,stage).get("max_qc_rounds")
        if custom is not None:
            return custom
    return db.execute("SELECT coalesce((SELECT value FROM system_settings WHERE key='max_qc_rounds'),4)").fetchone()[0]


def context_for(db,row):
    if row["context_json"]:
        return json.loads(row["context_json"])
    ep = row["episode"]
    prev = db.execute("""SELECT shot_no,storyboard_json FROM shots WHERE episode_id=?
                       ORDER BY shot_no DESC LIMIT 1""",(ep,)).fetchone()
    number = prev[0]+1 if prev else 1
    if row["reserved_shot"]:
        number=db.execute("SELECT shot_no FROM shots WHERE id=?",(row["reserved_shot"],)).fetchone()[0]
        prev=db.execute("SELECT shot_no,storyboard_json FROM shots WHERE story_episode=? AND shot_no<? ORDER BY shot_no DESC LIMIT 1",(ep,number)).fetchone()
    ctx = story.context(db,ep,number,json.loads(row["cast_json"]))
    summary = db.execute("""SELECT p.summary FROM episodes p JOIN episodes e
        ON p.project_id=e.project_id AND p.seq=e.seq-1 WHERE e.id=?""",(ep,)).fetchone()
    ctx["previous_episode"] = summary[0] if summary else ""
    ctx["previous_shot"] = json.loads(prev[1]) if prev and prev[1] else None
    if row["reserved_shot"]:
        import planning
        ctx["production"]=planning.context(db,row["reserved_shot"])
        flag=db.execute("SELECT use_previous FROM continuity WHERE shot=?",(row["reserved_shot"],)).fetchone()
        if flag and not flag[0]:
            ctx["previous_shot"]=None
            ctx["production"].pop("previous_notes",None)
    db.execute("UPDATE direction SET context_json=?,first_no=? WHERE id=?",
               (canonical(ctx),number,row["id"]))
    return ctx


def validate_board(raw,cast):
    board = Board.model_validate_json(raw)
    if any(set(shot.cast)-set(cast) for shot in board.shots):
        raise ValueError("unknown entity")
    return board


def approve(path,segment,version,*,connection=None):
    with story.transaction(path,connection) as db:
        row = db.execute("""SELECT d.*,v.board FROM direction d JOIN direction_versions v
            ON v.segment=d.id AND v.version=d.version
            WHERE d.id=? AND d.version=? AND d.state='approval'""",(segment,version)).fetchone()
        if not row:
            raise ValueError("stale approval")
        ep = row["episode"]
        ctx = json.loads(row["context_json"])
        cast = json.loads(row["cast_json"])
        now = story.context(db,ep,row["first_no"],cast)
        if any(ctx[k]!=now[k] for k in ("entities","style","rules")):
            raise ValueError("context changed; reject and refresh")
        ids = []
        previous=ctx.get("production",{}).get("previous_notes","")
        if not previous and not row["reserved_shot"]:
            previous=(ctx.get("previous_shot") or {}).get("continuity","")
        for number,shot in enumerate(validate_board(row["board"],cast).shots,row["first_no"]):
            if db.execute("SELECT 1 FROM shots WHERE episode_id=? AND shot_no=? AND id!=?",(ep,number,row["reserved_shot"] or -1)).fetchone():
                raise ValueError("occupied shot number")
            snapshot=story.context(db,ep,number,shot.cast)
            if previous:
                snapshot["previous_notes"]=previous
                snapshot["scene_change"]=not ids and ctx.get("production",{}).get("scene_change",False)
            sid,rev = story.snapshot(path,ep,number,shot.cast,connection=db,frozen=snapshot)
            db.execute("""INSERT INTO continuity(shot,notes) VALUES(?,?)
                ON CONFLICT(shot) DO UPDATE SET notes=excluded.notes""",(sid,shot.continuity))
            previous=shot.continuity
            db.execute("UPDATE shots SET status='PROMPT_PENDING',storyboard_json=? WHERE id=?",
                       (shot.model_dump_json(),sid))
            db.execute("INSERT INTO prompt_tasks(shot,segment,snapshot_revision) VALUES (?,?,?) ON CONFLICT(shot) DO UPDATE SET segment=excluded.segment,snapshot_revision=excluded.snapshot_revision,version=version+1",
                       (sid,segment,rev))
            apply_changes(path,db,sid,ep,number,shot.changes)
            ids.append(sid)
        db.execute("UPDATE direction SET state='approved' WHERE id=?",(segment,))
        return ids


def apply_changes(path,db,sid,ep,number,changes):
    """Only retire changes owned by this shot. Keep all earlier versions for audit."""
    updates={change.entity:change.state for change in changes}
    previous=dict(db.execute("SELECT entity,history FROM shot_state_writes WHERE shot=?",(sid,)))
    for entity,history in previous.items():
        old=db.execute("SELECT description FROM entity_state_history WHERE id=?",(history,)).fetchone()
        if updates.get(entity)==old[0]:
            del updates[entity]
            continue
        db.execute("UPDATE entity_state_history SET retired=1 WHERE id=?",(history,))
        db.execute("DELETE FROM shot_state_writes WHERE shot=? AND entity=?",(sid,entity))
        if entity not in updates:
            pid,seq=db.execute("SELECT project_id,seq FROM episodes WHERE id=?",(ep,)).fetchone()
            story.invalidate(db,pid,seq,number+1,entity)
    for entity,state in updates.items():
        history=story.set_state(path,entity,ep,number+1,state,connection=db)
        db.execute("INSERT OR REPLACE INTO shot_state_writes VALUES(?,?,?)",(sid,entity,history))


def reject(path,segment,version,feedback):
    if not feedback.strip():
        raise ValueError("feedback required")
    with story.transaction(path) as db:
        if not db.execute("""UPDATE direction SET feedback=?,version=version+1,context_json=NULL,
              state=CASE WHEN version>=? THEN 'review' ELSE 'pending' END
              WHERE id=? AND version=? AND state='approval'""",
              (feedback,bounds(db),segment,version)).rowcount:
            raise ValueError("stale draft")


def rewrite(path,shot,version,feedback):
    if not feedback.strip():
        raise ValueError("feedback required")
    with story.transaction(path) as db:
        if not db.execute("""UPDATE prompt_tasks SET version=version+1,feedback=?
            WHERE shot=? AND version=?""",(feedback,shot,version)).rowcount:
            raise ValueError("stale prompt")
        state = "PROMPT_REVIEW" if version>=bounds(db) else "PROMPT_PENDING"
        if not db.execute("""UPDATE shots SET status=?,prompt_json=NULL,updated_at=unixepoch()
              WHERE id=? AND status='IMAGE_PENDING' AND lock_token IS NULL
              AND NOT EXISTS(SELECT 1 FROM image_runs WHERE shot=shots.id AND phase NOT IN ('passed','review'))
              AND NOT EXISTS(SELECT 1 FROM jobs WHERE shot_id=? AND state NOT IN ('cancelled','done','failed'))""",
              (state,shot,shot)).rowcount:
            raise ValueError("shot unavailable")
        return state
