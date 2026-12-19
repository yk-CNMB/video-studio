"""Single operator console. No provider traffic or implicit render on startup."""
import asyncio
from contextlib import asynccontextmanager, suppress
from ipaddress import IPv4Address
import os
import storage
from pathlib import Path
import re
import shutil
import sqlite3
import stat
from typing import Literal

import anyio
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

import casting
import direction
import generation
import intake
import jobs
import maintenance as ops
import story
import workspace
from db import ROOT, connect, initialize, settings, sweep
from main import create_app


class Route(BaseModel):
    confirm_video: bool=False
    mode: Literal["local_only","api_only","local_first","api_first","custom"]
    ordered: list[tuple[Literal["local","api"],int]]


class Project(BaseModel):
    title: str = Field(min_length=1,max_length=150)
    text: str = Field(min_length=1,max_length=4000000)
    style: str = Field(default="",max_length=2000)


class Note(BaseModel):
    text: str = Field(min_length=1,max_length=4000)
    category: Literal["visual","audio"]="visual"


class Node(BaseModel):
    name: str = Field(min_length=1,max_length=100)
    address: IPv4Address
    port: int = Field(ge=1,le=65535)


class Person(BaseModel):
    name: str = Field(min_length=1,max_length=100)
    description: str = Field(max_length=4000)


class BodyReader:
    def __init__(self, request):
        self.parts = request.stream()
        self.left = b""

    def read(self, length):
        while not self.left:
            try:
                self.left = anyio.from_thread.run(self.parts.__anext__)
            except StopAsyncIteration:
                return b""
        block,self.left = self.left[:length],self.left[length:]
        return block


def stream(name, request):
    mime = {".mp4":"video/mp4",".webm":"video/webm",".mkv":"video/x-matroska",
            ".png":"image/png",".jpg":"image/jpeg",".webp":"image/webp",".wav":"audio/wav",".mp3":"audio/mpeg"}
    if not name or Path(name).name!=name or Path(name).suffix.lower() not in mime:
        raise HTTPException(404)
    with workspace.directory() as root:
        fd = storage.open(name,os.O_RDONLY|storage.NOFOLLOW|storage.NONBLOCK,dir_fd=root)
    file = os.fdopen(fd,"rb")
    meta = os.fstat(fd)
    size = meta.st_size
    if not stat.S_ISREG(meta.st_mode) or not size:
        file.close()
        raise HTTPException(404)
    start,end = 0,size-1
    from urllib.parse import quote
    headers = {"Accept-Ranges":"bytes","Content-Disposition":"inline; filename*=UTF-8''"+quote(name)}
    value = request.headers.get("range")
    if value:
        match = re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})",value)
        if match and any(match.groups()):
            a,b = match.groups()
            start = int(a) if a else max(0,size-int(b))
            if a and b:
                end = min(end,int(b))
        else:
            start = size
        if start>end:
            file.close()
            return Response(status_code=416,headers={"Content-Range":f"bytes */{size}"})
        headers["Content-Range"]=f"bytes {start}-{end}/{size}"
    headers["Content-Length"]=str(end-start+1)

    def chunks():
        with file:
            file.seek(start)
            remaining=end-start+1
            while remaining:
                block=file.read(min(262144,remaining))
                if not block:
                    raise OSError("media removed")
                remaining-=len(block)
                yield block

    args=dict(status_code=206 if value else 200,headers=headers,media_type=mime[Path(name).suffix.lower()])
    if request.method=="HEAD":
        file.close()
        return Response(**args)
    from starlette.background import BackgroundTask
    return StreamingResponse(chunks(),background=BackgroundTask(file.close),**args)


def console(path=ROOT/"studio.db"):
    state = {}

    def check():
        try:
            result = ops.tick(path)
            if result!=state:
                ops.logger(path).info("storage %s", result["state"])
            state.update(result)
        except Exception as exc:
            state.update(ready=False,state="error",backup=None)
            ops.logger(path).warning("monitor %s",type(exc).__name__)

    async def watch():
        while True:
            await asyncio.sleep(60)
            await asyncio.to_thread(check)

    @asynccontextmanager
    async def lifespan(app):
        initialize(path)
        for key in ops.private(path).glob("STUDIO_KEY_WEB_*"):
            if re.fullmatch("STUDIO_KEY_WEB_[0-9]+",key.name):
                os.environ[key.name]=key.read_text(encoding="utf8")
        sweep(path)
        jobs.recover(path)
        check()
        task = asyncio.create_task(watch())
        runner = asyncio.create_task(app.state.auto_watch())
        try:
            yield
        finally:
            runner.cancel()
            task.cancel()
            with suppress(asyncio.CancelledError):
                await runner
            with suppress(asyncio.CancelledError):
                await task
            for handler in ops.logger(path).handlers[:]:
                ops.logger(path).removeHandler(handler)
                handler.close()

    app = FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    files = {"/":"studio.html","/studio.js":"studio.js","/studio.css":"studio.css"}

    @app.middleware("http")
    async def gate(request, call_next):
        from ipaddress import ip_address,ip_network
        def permitted(host):
            if host in ("localhost","testserver","testclient","::1"):
                return True
            try:
                return any(ip_address(host) in ip_network(net) for net in
                           ("127.0.0.0/8","192.168.0.0/16","10.0.0.0/8","172.16.0.0/12"))
            except ValueError:
                return False
        if not request.client or not permitted(request.client.host) or not permitted(request.url.hostname):
            return Response(status_code=403)
        url = request.url.path
        if request.method not in ("GET","HEAD"):
            if request.headers.get("x-studio")!="1" or request.headers.get("origin",str(request.base_url).rstrip("/"))!=str(request.base_url).rstrip("/"):
                return Response(status_code=403)
        if url in files:
            response = FileResponse(ROOT/"web"/files[url])
        else:
            response = await call_next(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["Content-Security-Policy"]="default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response

    @app.exception_handler(sqlite3.IntegrityError)
    @app.exception_handler(ValueError)
    @app.exception_handler(KeyError)
    async def conflict(request,exc):
        return JSONResponse({"detail":"操作冲突 · "+str(exc)+""},409)

    @app.exception_handler(OSError)
    async def offline(request,exc):
        return JSONResponse({"detail":"存储错误 · "+str(exc)+""},503)

    def rows(sql,*args):
        with connect(path) as db:
            return [dict(r) for r in db.execute(sql,args)]

    @app.get("/status")
    def status():
        disk=shutil.disk_usage(path.parent)
        return dict(storage=state.copy(),free=round(disk.free*100/disk.total,1),
            workers=rows("SELECT worker,unixepoch()-last_seen age FROM worker_heartbeat"),
            counts=rows("SELECT stage,state,count(*) n FROM jobs GROUP BY stage,state"),
            totals=rows("SELECT (SELECT count(*) FROM projects) projects,(SELECT count(*) FROM episodes) episodes,(SELECT count(*) FROM compositions WHERE confirmed_at IS NOT NULL) masters")[0])

    @app.post("/backup")
    def backup():
        ops.snapshot(path,True)
        count=ops.restore_check(path)
        check()
        return {"message":f"已备份并在临时库恢复验证，共 {count} 个项目"}

    import screening
    screening.install(app,path)
    import diagnostics
    diagnostics.install(app,path,rows)
    import control
    control.install(app,path,rows)
    import plugins
    plugins.install(app,path,rows)
    import library
    library.install(app,path,rows)
    from workbench import mount
    app.state.adapters={}
    app.state.separator=None
    mount(app,path,rows,stream,BodyReader)

    @app.get("/tools")
    def tools():
        nodes=rows("SELECT * FROM compute_nodes ORDER BY id")
        for node in nodes:
            node["address"]=str(IPv4Address(node["address"]))
        return dict(nodes=nodes,policies=rows("SELECT * FROM generation_policy"),
            routes=rows("SELECT * FROM generation_routes WHERE enabled ORDER BY priority,id"))

    @app.post("/nodes")
    def node(item:Node):
        return rows("INSERT INTO compute_nodes(name,address,port) VALUES(?,?,?) RETURNING id",
                    item.name,int(item.address),item.port)

    @app.put("/policy/{kind}")
    def policy(kind:str,item:Route):
        for family,target in item.ordered:
            if family=="api" and not rows("""SELECT id FROM api_providers WHERE id=? AND stage=?""",target,kind):
                raise HTTPException(409,"供应商阶段不匹配或触及云视频限制")
        if kind=='video' and item.mode!='local_only' and any(f=='api' for f,_ in item.ordered) and not item.confirm_video:
            raise HTTPException(409,"请在视频生成中确认使用视频 API")
        generation.configure(path,kind,item.mode,item.ordered,confirm_video=item.confirm_video)

    # Reuse the validated CRUD handlers, excluding legacy probes, raw paths and public mounts.
    core=create_app(path)
    for route in core.routes:
        if getattr(route,"path","").startswith(("/api_providers","/system_settings","/api/v1/jobs")):
            app.router.routes.append(route)
    return app


app=console()
