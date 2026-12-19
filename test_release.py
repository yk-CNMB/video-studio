"""Isolated decision, storage and default configuration tests."""
import json
import os
import pytest
import asset_names
import quality
import workspace
from db import initialize,connect


def setup(path):
    initialize(path)
    with connect(path) as db:
        for table in ("compute_nodes","api_providers","projects","workflows"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]==0
        db.execute("""INSERT INTO shots(episode_id,shot_no,status,input_type,input_source,storyboard_json,prompt_json)
            VALUES('test',1,'IMAGE_PENDING','text','test','{"camera":"wide"}','{"positive":"test"}')""")
        db.execute("UPDATE system_settings SET value=12 WHERE key='max_qc_rounds'")
    run=quality.begin(path,1,2)
    r,d=quality.read(path,run)
    assert r["ceiling"]==12
    return r,d


def check(db,r,d,bad):
    r["phase"]="check"
    for axis in quality.CHECKS:
        phase=quality.move(db,r,d,dict(hard_fault=bad,reason=axis+" 道具状态不符"))
    return phase


@pytest.mark.parametrize("both_bad",[True,False])
def test_runner_up(tmp_path,both_bad):
    path=tmp_path/"test.db"
    r,d=setup(path)
    with connect(path) as db:
        for i in [1,2]:
            db.execute("INSERT INTO asset_versions(shot_id,asset_type,version_no,file_path) VALUES (1,'image',?,?)",(i,str(i)))
        db.execute("UPDATE asset_versions SET prompt=?", (json.dumps(d["prompt"]),))
        d["images"]=[1,2]
        r.update(phase="compare",round=12)
        assert quality.move(db,r,d,dict(winner=1))=="check"
        assert check(db,r,d,True)=="check"
        assert d["images"]==[2]
        if not both_bad:
            assert check(db,r,d,False)=="passed"
            assert db.execute("SELECT id FROM asset_versions WHERE is_final_selected").fetchone()[0]==2
            return
        assert check(db,r,d,True)=="compare"
        r["phase"]="compare"
        assert quality.move(db,r,d,dict(winner=1))=="review"
        assert not db.execute("SELECT 1 FROM asset_versions WHERE is_best_so_far OR is_final_selected").fetchone()
        db.execute("UPDATE shots SET status='IMAGE_REVIEW'")
        db.execute("UPDATE image_runs SET phase='review',round=12,best=1,data=?",(json.dumps(d),))
        msg=quality.explanation(db,1)
        assert "12/12" in msg and "道具状态不符" in msg
        quality.extend(db,1,15)
        assert tuple(db.execute("SELECT phase,round,ceiling,best FROM image_runs").fetchone())==("generate",13,15,1)


@pytest.mark.skipif(os.name!="posix",reason="Linux media storage")
def test_readable_file(tmp_path,monkeypatch):
    path=tmp_path/"test.db"
    setup(path)
    monkeypatch.setattr(workspace,"MOUNT",tmp_path)
    for i,kind,label,name in [(1,"image",None,"版本 1 · #1.png"),(2,"video","V1","V1 · #2.mp4")]:
        original="a"*64+name[-4:]
        (tmp_path/original).write_bytes(b"fixture")
        with asset_names.publication() as publish,connect(path) as db:
            aid=db.execute("INSERT INTO asset_versions(shot_id,asset_type,version_no,variant_label,file_path) VALUES(1,?,1,?,?)",(kind,label,original)).lastrowid
            assert publish(db,aid,original)==name
        assert (tmp_path/name).read_bytes()==b"fixture"
        assert not (tmp_path/original).exists()


def test_user_workflow(tmp_path):
    from fastapi.testclient import TestClient
    from portal import console
    path=tmp_path/"test.db"
    with TestClient(console(path),headers={"X-Studio":"1"}) as client:
        assert client.get("/imports").json()==[]
        assert client.get("/tools").json()["nodes"]==[]
        graph={"1":{"class_type":"KSampler","inputs":{"seed":123,"positive":["2",0]}},
               "2":{"class_type":"CLIPTextEncode","inputs":{"text":""}},
               "3":{"class_type":"SaveImage","inputs":{"images":["1",0]}}}
        imported=client.post("/imports",json=dict(kind="image",name="fixture",graph=graph,
            mapping={"positive":["2","text"],"seed":["1","seed"]},output="3"))
        imported.raise_for_status()
        result=client.post("/local-image",json=dict(workflow=-imported.json()["id"],
            ip="127.0.0.1",port=8188,values={},name="fixture"))
        assert result.is_success,result.text
        assert client.get("/tools").json()["nodes"][0]["address"]=="127.0.0.1"


def test_unbounded_rounds_and_recovery(tmp_path):
    import steps
    path=tmp_path/"test.db"
    r,d=setup(path)
    with connect(path) as db:
        db.execute("INSERT INTO projects(title) VALUES('sample')")
        db.execute("INSERT INTO episodes(id,project_id,seq,title,body) VALUES('test',1,1,'test','test')")
        db.execute("UPDATE shots SET project_id=1,story_episode='test'")
        db.execute("""INSERT INTO step_config VALUES(1,NULL,'2',1,'{"limit_rounds":false}')""")
        assert not steps.limited(db,1,"2")
        db.execute("""INSERT INTO asset_versions(shot_id,asset_type,version_no,file_path,prompt)
                      VALUES(1,'image',1,'first','{"positive":"test"}')""")
        d["images"]=[1]
        r["round"]=100
        assert check(db,r,d,True)=="generate"
        assert r["round"]==101
        db.execute("UPDATE image_runs SET round=101,phase='generate',best=1,data=?",(json.dumps(d),))
    r,d=quality.read(path,1)
    with connect(path) as db:
        db.execute("""INSERT INTO asset_versions(shot_id,asset_type,version_no,file_path,prompt)
                      VALUES(1,'image',2,'second','{"positive":"test"}')""")
        d["images"]=[2]
        assert check(db,r,d,False)=="passed"
        db.execute("""INSERT INTO step_config VALUES(1,1,'2',1,'{"limit_rounds":true}')""")
        assert steps.limited(db,1,"2")


def test_prompt_families():
    from prompt_rules import visual_guide
    for model,label in [("anima15","Anima"),("NAI4.5","NovelAI"),("flux.1","FLUX"),
                        ("sdxl-base","SDXL"),("animation-unknown","未知模型")]:
        result=visual_guide(dict(model=model,platform="ComfyUI",inputs=["positive"]))
        assert label in result and "negative 必须为空" in result


@pytest.mark.skipif(os.name!="posix",reason="Linux worker")
def test_audio_continues():
    from dubbing import next_take
    data=dict(take=1,round=100)
    assert next_take(dict(unlimited=True,ceiling=4),data,False,"too long")=="speak"
    assert data["round"]==101 and data["take"]==1
    assert next_take(dict(unlimited=True,ceiling=4),data,True,"ok")=="speak"
    assert data["take"]==2


def test_existing_history_survives_migration(tmp_path):
    import sqlite3
    from db import ROOT
    path=tmp_path/"v26.db"
    db=sqlite3.connect(path)
    try:
        db.executescript((ROOT/"schema.sql").read_text(encoding="utf8"))
        for migration in sorted(ROOT.glob("[0-9][0-9][0-9]_*.sql")):
            if int(migration.name[:3])<=26:
                db.executescript(migration.read_text(encoding="utf8"))
        db.execute("""INSERT INTO shots(episode_id,shot_no,status,input_type,input_source)
                    VALUES('test',1,'IMAGE_PENDING','text','test')""")
        db.execute("""INSERT INTO image_runs(shot,phase,round,ceiling,data)
                    VALUES(1,'generate',4,4,'{}')""")
        db.execute("""INSERT INTO qc_reviews(run,revision,round,step,inputs,result)
                    VALUES(1,1,1,'check','{}','{}')""")
        before=db.execute("SELECT COUNT(*) FROM step_logs").fetchone()[0]
        db.commit()
    finally:
        db.close()
    initialize(path)
    with connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0]>=27
        assert db.execute("SELECT count(*) FROM qc_reviews WHERE run=1").fetchone()[0]==1
        assert db.execute("SELECT count(*) FROM step_logs").fetchone()[0]==before
        db.execute("UPDATE image_runs SET round=101")
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
