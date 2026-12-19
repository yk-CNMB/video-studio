"""Shared configuration with per-stage provider ids for existing queues and history."""
import os
from fastapi import HTTPException
from db import connect
import story

TEXT={"storyboard","prompt","feedback_agent"}
STAGES=TEXT|{"image","video","tts","inpaint","vision","repair","listening",
             "review_1A","review_2","review_3","review_4","review_5"}


def model_for(stage,model,native):
    return "openai/"+model if stage in TEXT and not native else model


def adopt(db):
    # Compare resolved secrets only in memory. Keep every legacy provider and review binding.
    if not db.execute("SELECT 1 FROM api_providers WHERE preset_id IS NULL").fetchone():
        return
    groups={}
    for p in db.execute("SELECT * FROM api_providers ORDER BY id").fetchall():
        name=p["model_name"]
        native=p["stage"] in TEXT and not name.startswith("openai/")
        model=name.removeprefix("openai/") if p["stage"] in TEXT else name
        ref=p["api_key_ref"]
        key=os.getenv(ref) if ref and ref.startswith("STUDIO_KEY_") else None
        identity=(p["base_url"].rstrip("/"),(key,ref if not key else None),model,native,p["enabled"])
        if p["preset_id"]:
            groups[identity]=p["preset_id"]
            continue
        pid=groups.get(identity)
        if not pid:
            label=f'{p["provider"]} · {model}'[:70]
            if db.execute("SELECT 1 FROM api_presets WHERE name=?",(label,)).fetchone():
                label+=f' #{p["id"]}'
            pid=db.execute("INSERT INTO api_presets(name,model,native) VALUES(?,?,?)",
                           (label,model,native)).lastrowid
            groups[identity]=pid
        db.execute("UPDATE api_providers SET preset_id=? WHERE id=?",(pid,p["id"]))


def busy(db,pid):
    return db.execute("""SELECT 1 FROM renders r JOIN api_providers p
        ON r.endpoint='video-api/'||p.id WHERE p.preset_id=? AND r.phase NOT IN ('failed','verified')""",(pid,)).fetchone()


def attach(db,pid,stage):
    if stage not in STAGES:
        raise ValueError("未知环节")
    p=db.execute("""SELECT p.*,s.model,s.native,s.name FROM api_presets s
         JOIN api_providers p ON p.preset_id=s.id WHERE s.id=? ORDER BY p.id LIMIT 1""",(pid,)).fetchone()
    if not p:
        raise HTTPException(404,"预设已删除")
    row=db.execute("SELECT id FROM api_providers WHERE preset_id=? AND stage=?",(pid,stage)).fetchone()
    uid=row[0] if row else db.execute("""INSERT INTO api_providers(
         preset_id,stage,provider,model_name,base_url,api_key_ref,enabled,daily_calls)
         VALUES(?,?,?,?,?,?,?,?)""",(pid,stage,p["name"],model_for(stage,p["model"],p["native"]),
         p["base_url"],p["api_key_ref"],p["enabled"],p["daily_calls"])).lastrowid
    db.execute("""INSERT INTO generation_routes(kind,provider_id,priority)
        SELECT kind,?,(SELECT coalesce(max(priority),-1)+1 FROM generation_routes WHERE kind=? AND enabled=1)
        FROM generation_policy WHERE kind=?
        ON CONFLICT(kind,provider_id) DO UPDATE SET enabled=1,priority=excluded.priority
        WHERE generation_routes.enabled=0""",(uid,stage,stage))
    return uid


def install(app,path):
    @app.get("/api-presets")
    def catalog():
        with connect(path) as db:
            if db.execute("SELECT 1 FROM api_providers WHERE preset_id IS NULL").fetchone():
                db.execute("BEGIN IMMEDIATE")
                adopt(db)
            result={}
            for r in db.execute("""SELECT s.*,p.id uid,p.stage,p.base_url,p.enabled,
                 p.api_key_ref IS NOT NULL has_key FROM api_presets s JOIN api_providers p ON p.preset_id=s.id
                 ORDER BY s.id,p.id"""):
                item=result.setdefault(r["id"],dict(dict(r),members={},ids=[]))
                item["ids"].append(r["uid"])
                item["members"].setdefault(r["stage"],r["uid"])
            return list(result.values())

    @app.post("/api-presets/{pid}/use/{stage}")
    def use(pid:int,stage:str):
        with story.transaction(path) as db:
            return dict(id=attach(db,pid,stage))

    @app.put("/policy/{kind}/preset-order")
    def reorder(kind:str,ids:list[int]):
        # Change only API slots. Local workflows, consent and cooldown stay on their own rows.
        with story.transaction(path) as db:
            rows=db.execute("""SELECT id,provider_id FROM generation_routes
                WHERE kind=? AND enabled ORDER BY priority,id""",(kind,)).fetchall()
            by_provider={p:rid for rid,p in rows if p is not None}
            if not ids or sorted(ids)!=sorted(by_provider):
                raise HTTPException(409,"预设列表有变化，请刷新后再移动")
            order=iter(ids)
            for pos,(rid,p) in enumerate(rows):
                target=rid if p is None else by_provider[next(order)]
                db.execute("UPDATE generation_routes SET priority=? WHERE id=?",(pos,target))
        return dict(ordered=ids)

    @app.delete("/api-presets/{pid}")
    def delete(pid:int):
        from connections import release
        with story.transaction(path) as db:
            if busy(db,pid):
                raise HTTPException(409,"视频生成中，完成后再删除这个预设")
            refs={r[0] for r in db.execute("SELECT api_key_ref FROM api_providers WHERE preset_id=?",(pid,))}
            db.execute("DELETE FROM review_routes WHERE provider IN (SELECT id FROM api_providers WHERE preset_id=?)",(pid,))
            if not db.execute("DELETE FROM api_presets WHERE id=?",(pid,)).rowcount:
                raise HTTPException(404,"预设已删除")
        for ref in refs:
            release(path,ref)
        return dict(message="已删除预设并移除各步引用")
