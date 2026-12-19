import asset_names
"""Opt-in asynchronous video endpoints. Never replay an ambiguous submission."""
import asyncio
import hashlib
import json
import os
import storage
import re
from uuid import uuid4

import aiohttp
import generation, operations, renders, routing, story, transfer, workspace
from db import connect
from jobs import event


def headers(node):
    ref=node["api_key_ref"]
    if not ref:
        return {}
    if not ref.startswith("STUDIO_KEY_") or not os.getenv(ref):
        raise ValueError("视频预设密钥不可用")
    return {"Authorization":"Bearer "+os.environ[ref]}


def eligible(db,source,shot):
    if source.family!="api" or source not in generation.candidates(db,"video"):
        return
    row=db.execute("""SELECT * FROM ready_video WHERE (? IS NULL OR shot=?)
                      ORDER BY priority,job LIMIT 1""",(shot,shot)).fetchone()
    node=db.execute("SELECT * FROM api_providers WHERE id=? AND stage='video'",
                    (source.target,)).fetchone()
    if row:
        import steps
        mode=db.execute("SELECT mode FROM generation_policy WHERE kind='video'").fetchone()[0]
        if mode in ("local_first","custom") and not steps.options(db,row["shot"],"3").get("allow_cloud_video_fallback"):
            return
    if row and node and not renders.current(db,"video-api/"+str(source.target)):
        return dict(row),dict(node)


def frame(candidate):
    name=candidate["file_path"]
    if not re.fullmatch(asset_names.STEM+r"\.(jpg|png|webp)",name):
        raise ValueError("无效首帧")
    with workspace.directory() as root:
        with os.fdopen(storage.open(name,os.O_RDONLY|storage.NOFOLLOW,dir_fd=root),"rb") as f:
            if os.fstat(f.fileno()).st_size>20*1024**2:
                raise ValueError("首帧超过 20 MB")
            data=f.read()
    if hashlib.sha256(data).hexdigest()!=candidate["sha256"]:
        raise ValueError("首帧校验不通过")
    return data


def reserve(path,source,shot,pair):
    c,node=pair
    spec=json.loads(c["spec"])
    board,prompt=spec["board"],spec["prompt"]
    text="，".join(str(s) for s in (prompt.get("description") or prompt.get("positive"),
             board.get("action"),board.get("camera")) if s) or "保持原图构图，运动自然"
    seconds=min((4,8,12),key=lambda n:abs(n*1000-(board.get("duration_ms") or 4000)))
    params=dict(prompt=text,seconds=str(seconds),model=node["model_name"])
    body=json.dumps(dict(params,url=node["base_url"]),sort_keys=True)
    job=c["job"]
    endpoint="video-api/"+str(source.target)
    key=uuid4().hex
    with story.transaction(path) as db:
        if eligible(db,source,shot)!=pair:
            return
        if not db.execute("""INSERT INTO api_usage(request_id,provider_id,shot,stage)
                 SELECT ?,?,?,'3' FROM production_limits WHERE daily_calls=0 OR daily_calls>
                 (SELECT count(*) FROM api_usage WHERE started_at>=unixepoch('now','start of day'))""",
                 (key,source.target,c["shot"])).rowcount:
            return
        db.execute("""INSERT INTO renders(job_id,workflow,digest,output_node,route_id,phase,endpoint)
                   VALUES(?,?,?,'content',?,'submitting',?)""",
                   (job,body,hashlib.sha256(body.encode()).hexdigest(),source.route,endpoint))
        db.execute("INSERT INTO remote_jobs(job_id,request_key,phase) VALUES(?,?,'submitting')",(job,key))
        db.execute("UPDATE jobs SET state='unknown' WHERE id=?",(job,))
        db.execute("INSERT INTO rendered_prompts VALUES(?,?,?)",(job,node["model_name"],text))
        db.execute("""INSERT INTO generation_history(task_key,kind,source,outcome)
                     SELECT task_key,'video',?,'reserved' FROM jobs WHERE id=?""",(endpoint,job))
        event(db,job,"视频 API 提交 · "+node["provider"])
        return renders.current(db,endpoint),params


async def submit(session,path,source,shot):
    with connect(path) as db:
        pair=eligible(db,source,shot)
    if not pair:
        return
    c,node=pair
    try:
        auth=headers(node)
        data=await asyncio.to_thread(frame,c)
    except (ValueError,OSError):
        return
    form=aiohttp.FormData()
    ext=c["file_path"].split(".")[-1]
    form.add_field("input_reference",data,filename="frame."+ext,content_type="image/"+("jpeg" if ext=="jpg" else ext))
    bound=reserve(path,source,shot,pair)
    if not bound:
        return
    item,params=bound
    key=item["request_key"]
    try:
        for name,value in params.items():
            form.add_field(name,value)
        async with asyncio.timeout(30),session.post(node["base_url"].rstrip("/")+"/videos",
                data=form,headers={**auth,"Idempotency-Key":key},allow_redirects=False) as response:
            if response.status==429:
                routing.cooldown(path,node,response.headers.get("Retry-After"))
                with story.transaction(path) as db:
                    db.execute("DELETE FROM renders WHERE job_id=? AND phase='submitting'",(c["job"],))
                    db.execute("DELETE FROM remote_jobs WHERE request_key=?",(key,))
                    db.execute("DELETE FROM rendered_prompts WHERE job=?",(c["job"],))
                    db.execute("UPDATE jobs SET state='pending' WHERE id=?",(c["job"],))
                    event(db,c["job"],"视频 API 限流 HTTP 429，已冷却")
                operations.record(path,key)
                return
            if 400<=response.status<500 and response.status!=408:
                renders.update(path,item,"failed")
                operations.record(path,key)
                with connect(path) as db:
                    event(db,c["job"],f"视频 API 拒绝 HTTP {response.status}")
                return "failed"
            if response.status>=300:
                raise ValueError(f"HTTP {response.status}")
            rid=(await response.json())["id"]
            if not isinstance(rid,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}",rid):
                raise ValueError("无效视频任务编号")
        renders.update(path,item,"running",rid)
        operations.record(path,key)
        return "submitted"
    except (TimeoutError,aiohttp.ClientError,ValueError,TypeError,KeyError,OSError) as exc:
        renders.update(path,item,"unknown")
        routing.cooldown(path,node,None)
        operations.record(path,key,uncertain=True)
        with connect(path) as db:
            event(db,c["job"],"视频 API 提交结果未知，禁止重复提交 · "+type(exc).__name__)
        return "unknown"


async def poll(session,path,item):
    rid=item["remote_id"]
    if not rid:
        renders.update(path,item,"unknown")
        return "unknown"
    with connect(path) as db:
        node=db.execute("SELECT * FROM api_providers WHERE id=? AND stage='video'",
                        (int(item["endpoint"].split("/")[1]),)).fetchone()
    if not node or node["base_url"]!=json.loads(item["workflow"])["url"]:
        return "endpoint_changed"
    url=node["base_url"].rstrip("/")+"/videos/"+rid
    auth=headers(node)
    async with session.get(url,headers=auth,allow_redirects=False) as response:
        if response.status!=200:
            raise OSError(f"视频任务查询 HTTP {response.status}")
        info=await response.json()
    if info["status"] in ("failed","cancelled","canceled"):
        renders.update(path,item,"failed")
        return "failed"
    if info["status"]!="completed":
        renders.update(path,item,"running",progress=str(info.get("progress",""))[:12])
        return "running"
    renders.update(path,item,"downloading")
    await transfer.download(session,path,item,{},url=url+"/content",auth=auth)
    return "verified"
