"""Production entry points, isolated disk, scripted media and a restart between phases."""
import json
from uuid import uuid4

from fastapi.testclient import TestClient
import assembly,automation,casting,comfy,generation,media_api,portal,renders,speech,video,workspace
from db import connect,initialize
from contextlib import contextmanager
import os
import pytest

import workspace
import media8
from db import initialize


@pytest.fixture
def disk(tmp_path,monkeypatch):
    folder=tmp_path/"work"
    folder.mkdir()
    @contextmanager
    def directory():
        fd=os.open(folder,os.O_DIRECTORY)
        try:
            yield fd
        finally:
            os.close(fd)
    monkeypatch.setattr(workspace,"directory",directory)
    monkeypatch.setattr(workspace,"status",lambda *a:{"ready":True})
    path=tmp_path/"test.db"
    initialize(path)
    return path,folder



GRAPH={"1":{"class_type":"OfflineFixture","inputs":{"image":"","seed":0,"duration":0}}}
MAP={"image":("1","image"),"seed":("1","seed"),"duration_ms":("1","duration")}
from toolchain import FunctionTool,canonical
from workbench import Action


def test_two_shot_playback_after_restart(disk,monkeypatch):
    path,folder=disk
    app=portal.console(path)
    c=TestClient(app,headers={"X-Studio":"1"})
    c.post("/projects",json={"title":"夜"}).raise_for_status()
    c.post("/projects/1/entities",json={"name":"小雨","description":"白外套","voice":"test"}).raise_for_status()
    data=c.post("/projects/1/import",json={"title":"夜","text":"她推门走进雨中。她回头告别。"}).json()
    with connect(path) as db:
        db.execute("INSERT INTO compute_nodes(name,address,port) VALUES('offline',2130706433,8100)")
        assert db.execute("SELECT count(*) FROM shots").fetchone()[0]==2
    for kind in ("storyboard","prompt","image","vision","video","tts","listening"):
        generation.configure(path,kind,"local_only",[("local",1)])
    video.configure(path,1,GRAPH,MAP,"1")
    frame=workspace.sandbox(["ffmpeg","-v","error","-f","lavfi","-i","color=size=64x64",
        "-frames:v","1","-c:v","png","-threads","1","-f","image2pipe","-"],capture=True).stdout

    async def board(src,key,payload):
        ctx=payload["inputs"]["context"]
        cuts=json.loads(await script_board(src,key,payload))["shots"]
        if ctx["number"]==2:
            assert ctx["previous_shot"]["action"]==cuts[0]["action"]
            assert "淋湿" in ctx["entities"][0]["state"]
        return canonical({"shots":[cuts[ctx["number"]-1]]})

    async def picture(src,key,payload):
        return media_api.save_image(path,payload["inputs"]["shot"],frame)

    async def review(src,key,payload):
        p=payload["inputs"]
        result=dict(hard_fault=False,reason="ok")
        if p.get("opponent"):
            result["winner"]="A"
        if p["task"]=="compare":
            return canonical(dict(winner=p["images"][0]["id"],reason="sample"))
        if p["task"]=="video_review":
            result["windows"]=[dict(start_ms=800,end_ms=2000) for _ in p["dialogue"]]
        return canonical(result)

    async def tone(src,key,x):
        name=uuid4().hex+".wav"
        workspace.sandbox(["ffmpeg","-v","error","-nostdin","-n","-f","lavfi","-i",
            "sine=frequency=440:sample_rate=24000","-t","0.8",name])
        yield (folder/name).read_bytes()

    async def local_render(path,shot):
        with connect(path) as db:
            node=generation.candidates(db,"video")[0]
            cand=video.pending(db,node,shot)
        job=renders.reserve(path,"offline",node,3,candidate=cand,remote_name="first.png",shot=shot)
        renders.update(path,job,"downloading","mock-"+str(job["job_id"]))
        name=uuid4().hex+".mp4"
        workspace.sandbox(["ffmpeg","-v","error","-nostdin","-n","-f","lavfi","-i",
            "testsrc2=size=320x180:rate=12","-t","4","-c:v","libx264","-threads","1",name])
        renders.complete(path,job,name,assembly.digest(name),(folder/name).stat().st_size,publish_file=True)
        return "verified"

    monkeypatch.setattr(comfy,"tick",local_render)
    tools={(k,"local",1):FunctionTool(fn) for k,fn in dict(storyboard=board,prompt=script_prompt,
            image=picture,vision=review,listening=review).items()}
    tools["tts","local",1]=speech.WaveTool(path,tone)
    app.state.adapters.update(tools)
    for i in range(220):
        if i==10:
            initialize(path)
            app=portal.console(path)
            app.state.adapters.update(tools)
        automation.turn(path,app.state.auto_step,Action)
        with connect(path) as db:
            pending=db.execute("SELECT count(*) FROM automation WHERE mode>0").fetchone()[0]
            if not pending:
                break
            db.execute("UPDATE automation SET due=0 WHERE mode>0 AND note NOT LIKE '等待分镜%'")
            if db.execute("SELECT count(*) FROM image_backlog").fetchone()[0]==0:
                db.execute("UPDATE automation SET due=0 WHERE mode>0")
    with connect(path) as db:
        assert db.execute("SELECT count(*) FROM shots WHERE status='COMPOSED'").fetchone()[0]==2,[
            tuple(r) for r in db.execute("SELECT shot,note,status FROM automation JOIN shots ON shots.id=shot")]
        assert all(" · #" in r[0] for r in db.execute("SELECT file_path FROM asset_versions WHERE asset_type IN ('image','video','final')"))
    master=c.post("/projects/1/episodes/"+data["eid"]+"/assemble")
    master.raise_for_status()
    assert master.json()["state"]=="passed"
    url="/projects/1/library/"+str(master.json()["id"])
    assert "明天见" in c.get(url+"/subtitles").text
    c.post(url+"/confirm").raise_for_status()
    assert c.get("/projects/1/library").json()[0]["confirmed_at"]

async def script_board(source,key,payload):
    who = payload["inputs"]["context"]["entities"][0]["id"]
    common = dict(cast=[who],lighting="蓝灰色路灯",transition="切",duration_ms=4000,action_ms=2800)
    return canonical({"shots":[
        dict(**common,framing="中景",camera="跟拍",action="推门走进雨中",dialogue=[],
             changes=[dict(entity=who,state="淋湿的白外套")]),
        dict(**common,framing="近景",camera="固定",action="回头告别",changes=[],
             dialogue=[dict(speaker=who,text="明天见。",emotion="温柔",start_ms=800,speech_ms=1200)])]})


async def script_prompt(source,key,payload):
    data = payload["inputs"]
    positive = "，".join([data["board"]["framing"],data["board"]["action"],
                        data["context"]["entities"][0]["state"],data["board"]["lighting"]])
    return canonical(dict(positive=positive,negative="画面模糊，角色重复",loras=[],references=[]))
