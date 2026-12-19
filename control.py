"""Operator controls never delete task history or retry ambiguous submissions."""
from typing import Literal
from pydantic import BaseModel,Field
from fastapi import HTTPException
import automation,steps,story
from db import connect


class Batch(BaseModel):
    shots:list[int]=Field(min_length=1,max_length=500)
    action:Literal["pause","resume","first","cancel","normal"]


def install(app,path,rows):
    @app.get("/queue")
    def queue(offset:int=0):
        items=rows("""SELECT s.id,s.project_id,p.title,e.seq,s.shot_no,s.status,s.priority,
                coalesce(a.mode,0) mode,a.note,a.due,s.needs_review
            FROM shots s JOIN projects p ON p.id=s.project_id JOIN episodes e ON e.id=s.story_episode
            LEFT JOIN automation a ON a.shot=s.id WHERE p.deleted_at IS NULL AND s.final_id IS NULL
            AND s.status NOT IN ('COMPOSED','SKIPPED') ORDER BY s.priority,s.id LIMIT 101 OFFSET ?""",max(0,offset))
        for item in items:
            item["stage"]=steps.stage_of(item["status"])
        usage=rows("""SELECT u.provider_id,coalesce(p.provider,'已移除') provider,p.daily_calls,
            count(*) calls,sum(u.tokens) tokens,sum(u.cost_micros) cost,count(*)-count(u.cost_micros) unpriced,
            sum(u.state!='completed') uncertain FROM api_usage u LEFT JOIN api_providers p ON p.id=u.provider_id
            WHERE u.started_at>=unixepoch('now','start of day') GROUP BY u.provider_id""")
        metrics=rows("""SELECT p.title,e.seq,s.shot_no,u.shot,count(*) calls,sum(u.tokens) tokens,
                        sum(u.cost_micros) cost,count(*)-count(u.cost_micros) unpriced
            FROM api_usage u JOIN shots s ON s.id=u.shot JOIN projects p ON p.id=s.project_id
            JOIN episodes e ON e.id=s.story_episode
            WHERE u.started_at>=unixepoch('now','start of day') AND p.deleted_at IS NULL
            GROUP BY u.shot ORDER BY calls DESC LIMIT 100""")
        performance=rows("""SELECT provider,count(*) attempts,sum(status='submitted') successes,
             round(avg(json_extract(detail_json,'$.ms'))) ms FROM step_logs
             WHERE created_at>=unixepoch('now','start of day') AND provider IS NOT NULL
             AND json_type(detail_json,'$.ms') IS NOT NULL AND status IN ('submitted','error')
             GROUP BY provider""")
        return dict(items=items[:100],more=len(items)>100,usage=usage,metrics=metrics,performance=performance,
                    limit=rows("SELECT daily_calls FROM production_limits")[0]["daily_calls"])

    @app.put("/queue/providers/{uid}/limit")
    def provider_budget(uid:int,calls:int):
        if not 0<=calls<=1000000:
            raise HTTPException(422,"调用上限超出范围")
        with connect(path) as db:
            if not db.execute("UPDATE api_providers SET daily_calls=? WHERE id=?",(calls or None,uid)).rowcount:
                raise HTTPException(404)

    @app.put("/queue/limit")
    def budget(calls:int):
        if not 0<=calls<=1000000:
            raise HTTPException(422,"调用上限超出范围")
        with connect(path) as db:
            db.execute("UPDATE production_limits SET daily_calls=?",(calls,))

    @app.post("/queue")
    def change(batch:Batch):
        with story.transaction(path) as db:
            for sid in set(batch.shots):
                s=db.execute("""SELECT s.* FROM shots s JOIN projects p ON s.project_id=p.id
                    WHERE s.id=? AND p.deleted_at IS NULL AND final_id IS NULL AND status NOT IN ('COMPOSED','SKIPPED')""",(sid,)).fetchone()
                if not s:
                    raise HTTPException(409,"队列已变化，请刷新")
                action=batch.action
                if action in ("first","normal"):
                    db.execute("UPDATE shots SET priority=? WHERE id=?",(0 if action=="first" else 100,sid))
                    db.execute("UPDATE jobs SET priority=? WHERE shot_id=? AND state='pending'",(0 if action=="first" else 100,sid))
                else:
                    if action=="resume" and (s["needs_review"] or db.execute(
                            "SELECT 1 FROM jobs WHERE shot_id=? AND state='unknown'",(sid,)).fetchone()):
                        raise HTTPException(409,f"镜头 {sid} 需要先核对，请勿重复提交")
                    automation.set_mode(db,sid,int(action=="resume"))
                    if action=="cancel":
                        db.execute("UPDATE automation SET note='已撤出自动队列，可恢复' WHERE shot=?",(sid,))
                steps.log(db,sid,steps.stage_of(s["status"]),"队列操作",info={"action":action})
        return {"count":len(set(batch.shots))}
