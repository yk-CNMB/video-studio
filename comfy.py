import asset_names
"""Opt-in local adapter. One polling cycle per invocation, no background startup."""
import asyncio
import fcntl
import json
import time
from generation import comfy_endpoint as endpoint
import os
import re
import subprocess
from urllib.parse import quote

import aiohttp

import renders
import seeds
import generation
import transfer
import video
import workspace
from db import connect, settings


def identify(key, queue, history):
    entries = queue["queue_running"] + queue["queue_pending"]
    entries += [h["prompt"] for h in history.values() if "prompt" in h]
    matches = {r[1] for r in entries if len(r)>3 and isinstance(r[3],dict)
               and r[3].get("client_id")==key}
    return matches.pop() if len(matches)==1 else None


def output_file(record, node):
    out = record["outputs"][node]
    files = [f for k in ("images","gifs","videos") for f in out.get(k,[])
             if f.get("type")=="output"]
    if len(files)!=1:
        raise ValueError("one final file required per render")
    f = files[0]
    name, folder = f["filename"],f.get("subfolder","")
    if (not name or "/" in name or folder.startswith("/") or
            any(s in name+folder for s in ("..",":","\\","\x00"))):
        raise ValueError("unsafe remote filename")
    return {"filename":name,"subfolder":folder,"type":"output"}


async def request(session, url, payload=None):
    method = "POST" if payload is not None else "GET"
    async with session.request(method,url,json=payload,allow_redirects=False) as response:
        if response.status != 200:
            err=OSError(f"ComfyUI HTTP {response.status}: {await response.text()}")
            err.status_code=response.status
            raise err
        return await response.json()


async def progress(session, path, item):
    url = item["endpoint"]+"/ws?clientId="+item["request_key"]
    async with asyncio.timeout(2):
        async with session.ws_connect(url,max_msg_size=1024*1024) as ws:
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                packet = msg.json()
                data = packet.get("data",{})
                if packet.get("type") in ("executing","progress") and data.get("prompt_id")==item["remote_id"]:
                    mark = json.dumps([data.get(k) for k in ("node","value","max")])
                    if mark != item["progress"]:
                        renders.update(path,item,"running",progress=mark)
                        return True
    return False


def node_url(source):
    return endpoint({"comfyui_ip":source.address, "comfyui_port":source.port})


def audit_error(path,jid,exc,action="ComfyUI",**extra):
    import steps
    with connect(path) as db:
        row=db.execute("SELECT shot_id,stage,retries FROM jobs WHERE id=?",(jid,)).fetchone()
        if not row or not row[0]:
            return
        if db.execute("""SELECT 1 FROM step_logs WHERE shot_id=? AND action=? AND status='error'
                    AND created_at>=unixepoch()-10""",(row[0],action)).fetchone():
            return
        steps.log(db,row[0],str(row[1]),action,"error",
                  dict(steps.failure(exc),job=jid,retries=row[2],**extra),
                  str(exc) or type(exc).__name__,"ComfyUI")


async def cycle(session,path,host=None,shot=None):
    cfg = settings(path)
    if host and host.startswith("video-api/"):
        import video_api
        with connect(path) as db:
            remote=renders.current(db,host)
        if not remote:
            return "idle"
        if not workspace.status(path,cfg)["ready"]:
            return "workspace_waiting"
        return await video_api.poll(session,path,remote)
    with connect(path) as db:
        item = renders.current(db,host) if host else None
        if host and not item:
            return "idle"
        waiting = db.execute("""SELECT j.stage,j.id,r.image_kind FROM renders r JOIN jobs j ON j.id=r.job_id
            JOIN shots s ON s.id=j.shot_id WHERE r.phase='queued' AND j.state='pending'
            AND s.needs_review=0 AND j.next_at<=unixepoch() AND j.stage=2 AND (? IS NULL OR j.shot_id=?)
            AND NOT EXISTS(SELECT 1 FROM projects WHERE id=s.project_id AND deleted_at IS NOT NULL)
            AND coalesce((SELECT enabled FROM step_config c WHERE c.project_id=s.project_id
              AND c.stage='2' AND (shot_id IS NULL OR shot_id=s.id) AND enabled IS NOT NULL
              ORDER BY shot_id DESC LIMIT 1),1) LIMIT 1""",(shot,shot)).fetchone()
        if not waiting:
            waiting = db.execute("SELECT 3,job FROM ready_video WHERE (? IS NULL OR shot=?) LIMIT 1",(shot,shot)).fetchone()
        if item:
            hosts = {endpoint({"comfyui_ip":ip,"comfyui_port":port}) for ip,port in
                     db.execute("SELECT address,port FROM compute_nodes WHERE enabled=1")}
            host = item["endpoint"]
            if host not in hosts:
                return "endpoint_changed"
        elif waiting:
            options = generation.candidates(db,waiting[2] if waiting[0]==2 else "video")
    if not item and not waiting:
        return "idle"
    if not workspace.status(path,cfg)["ready"]:
        return "workspace_waiting"
    if not item:
        # Already materialized graphs can only go to compatible local nodes.
        for source in options:
            if source.family=="api" and waiting[0]==3:
                import video_api
                result=await video_api.submit(session,path,source,shot)
                if result:
                    return result
                continue
            if source.family != "local":
                continue
            try:
                host = node_url(source)
                with connect(path) as db:
                    if renders.current(db,host):
                        continue
                    candidate = video.pending(db,source,shot) if waiting[0]==3 else None
                    if waiting[0]==3 and candidate is None:
                        continue
                async with asyncio.timeout(3):
                    queue = await request(session,host+"/queue")
                if queue["queue_running"] or queue["queue_pending"]:
                    continue
            except (OSError,aiohttp.ClientError,ValueError,KeyError) as exc:
                audit_error(path,waiting[1],exc,"节点探测失败",node=source.target,cooldown_s=30)
                with connect(path) as db:
                    db.execute("""UPDATE compute_nodes SET cooldown_until=max(cooldown_until,unixepoch()+30)
                                  WHERE id=? AND address=? AND port=?""",
                               (source.target,source.address,source.port))
                continue
            remote_name = None
            if candidate:
                import model_context,director
                with connect(path) as db:
                    rewrite=model_context.video_request(db,candidate)
                if rewrite:
                    await model_context.rewrite(path,rewrite,director.text_tools(path))
                try:
                    remote_name = await upload_file(host,candidate["file_path"],candidate["sha256"])
                except (FileNotFoundError,ValueError):
                    video.defer(path,candidate)
                    return "frame_unavailable"
                except (OSError,aiohttp.ClientError,KeyError):
                    continue
                if not workspace.status(path,settings(path))["ready"]:
                    return "workspace_waiting"
            item = renders.reserve(path,host,source,waiting[0],candidate=candidate,remote_name=remote_name,shot=shot)
            if not item:
                continue
            break
        else:
            return "waiting_local"
        try:
            result = await request(session,host+"/prompt",
                {"prompt":seeds.normalize(json.loads(item["workflow"])),"client_id":item["request_key"]})
            remote = result["prompt_id"]
            if not isinstance(remote,str) or not remote:
                raise ValueError("missing prompt id")
            renders.update(path,item,"running",remote)
            return "submitted"
        except Exception as exc:
            audit_error(path,item["job_id"],exc,"提交结果未知")
            renders.update(path,item,"unknown")
            return "unknown"
    remote = item["remote_id"]
    if not remote:
        async with asyncio.timeout(3):
            queue = await request(session,host+"/queue")
        history = await request(session,host+"/history?max_items=20")
        remote = identify(item["request_key"],queue,history)
        if not remote:
            renders.update(path,item,"unknown")
            return "unknown"
        renders.update(path,item,"running",remote)
        item["remote_id"] = remote
    history = await request(session,host+"/history/"+quote(remote,safe=""))
    if remote in history:
        record = history[remote]
        status = record.get("status",{})
        if status.get("status_str")=="error":
            audit_error(path,item["job_id"],RuntimeError(json.dumps(status,ensure_ascii=False)),"渲染失败")
            renders.update(path,item,"failed")
            return "failed"
        if status.get("completed") and status.get("status_str")=="success":
            params = output_file(record,item["output_node"])
            renders.update(path,item,"downloading")
            await transfer.download(session,path,item,params)
            return "verified"
    try:
        if await progress(session,path,item):
            return "running"
    except (TimeoutError,aiohttp.ClientError,ValueError):
        pass
    if time.time()-item["changed"] >= 1800:
        renders.update(path,item,"stalled")
        return "stalled"
    return item["phase"]


async def tick(path,shot=None):
    with path.with_suffix(".db.render.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return "busy"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30,ceil_threshold=60),
                    trust_env=False,auto_decompress=False) as session:
                with connect(path) as db:
                    hosts = [row[0] for row in db.execute("""SELECT endpoint FROM renders r JOIN jobs j ON j.id=r.job_id
                             WHERE phase NOT IN ('queued','verified','failed') AND (? IS NULL OR j.shot_id=?)""",(shot,shot))]
                results = await asyncio.gather(cycle(session,path,shot=shot),
                    *(cycle(session,path,h) for h in hosts),return_exceptions=True)
                states = ["degraded" if isinstance(r,Exception) else r for r in results]
                for host,result in zip(hosts,results[1:]):
                    if isinstance(result,Exception):
                        with connect(path) as db:
                            active=renders.current(db,host)
                        if active:
                            audit_error(path,active["job_id"],result,"渲染中断")
                if "degraded" in states:
                    return "degraded"
                return next((s for s in states if s not in ("waiting_local","idle")),states[0])
        except (aiohttp.ClientConnectionError,TimeoutError):
            return "offline"
        except (OSError,aiohttp.ClientError,ValueError,KeyError,TypeError,subprocess.SubprocessError):
            return "degraded"


async def upload_reference(path, reference_id, node_id=None):
    """Only registered immutable reference files, never caller-provided paths."""
    with connect(path) as db:
        row = db.execute("SELECT filename,sha256 FROM entity_references WHERE id=?",
                         (reference_id,)).fetchone()
    if not row or not re.fullmatch(r"[a-f0-9]{32}\.(png|jpg|webp)", row[0]):
        raise ValueError("unregistered reference")
    if node_id is None:
        host = endpoint(settings(path))
    else:
        with connect(path) as db:
            node = db.execute("SELECT address,port FROM compute_nodes WHERE id=? AND enabled=1",
                              (node_id,)).fetchone()
        if not node:
            raise ValueError("unavailable node")
        host = endpoint({"comfyui_ip":node[0],"comfyui_port":node[1]})
    return await upload_file(host,row[0],row[1])


async def upload_file(host,name,digest):
    import hashlib
    if not re.fullmatch(asset_names.STEM+r"\.(png|jpg|webp)", name) or not digest:
        raise ValueError("unverified local image")
    with workspace.directory() as root:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=root)
        with os.fdopen(fd,"rb") as src:
            if hashlib.file_digest(src,"sha256").hexdigest() != digest:
                raise ValueError("reference changed")
            src.seek(0)
            return await upload_image(host,digest+"."+name.rsplit(".",1)[1],src)


async def upload_tail(path,node,data):
    import hashlib
    with connect(path) as db:
        row=db.execute("SELECT address,port FROM compute_nodes WHERE id=? AND enabled=1",(node,)).fetchone()
    if not row:
        raise ValueError("unavailable node")
    host=endpoint({"comfyui_ip":row[0],"comfyui_port":row[1]})
    return await upload_image(host,hashlib.sha256(data).hexdigest()+".jpg",data)


async def upload_image(host,name,src):
    form = aiohttp.FormData()
    form.add_field("image",src,filename=name)
    form.add_field("type","input")
    async with asyncio.timeout(30), aiohttp.ClientSession(trust_env=False) as session:
        async with session.post(host+"/upload/image",data=form,allow_redirects=False) as response:
            if response.status != 200:
                raise OSError("upload failed")
            result = await response.json()
            if not re.fullmatch(r"[a-zA-Z0-9_. ()-]+\.(png|jpg|webp)",result["name"]):
                raise ValueError("invalid input name")
            return result["name"]
