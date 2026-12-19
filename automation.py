"""One reversible step per turn, using the same operations as the workbench."""
import asyncio
import logging
from fastapi import HTTPException
from db import connect
import steps

log = logging.getLogger("uvicorn.error")


def set_mode(db, sid, mode):
    db.execute("""INSERT INTO automation(shot,mode,note,paused) VALUES(?,?,?,?)
        ON CONFLICT(shot) DO UPDATE SET mode=excluded.mode,version=version+1,
        due=0,note=excluded.note,paused=excluded.paused""", (sid, mode, ("已暂停","正在排队","等待渲染")[mode],mode==0))


def video_wait(db,sid):
    row=db.execute("""SELECT b.reason FROM video_scope v JOIN image_backlog b ON
        v.strategy='all' OR (v.strategy='project' AND (b.project_id=v.project_id OR b.project_id IS NULL))
        OR (v.strategy='available' AND b.runnable=1) WHERE v.id=? LIMIT 1""",(sid,)).fetchone()
    return f"等待分镜和图片完成，前面还有{row[0]}" if row else ""


def advance(path, row, execute, action):
    sid, mode = row["id"], row["mode"]
    status = row["status"]
    stage = steps.stage_of(status)
    if row["final_id"] or status in ("COMPOSED","SKIPPED"):
        return 0,"已停止，成片需手动确认",0
    if row["needs_review"] or status.endswith("_REVIEW"):
        return 0,"请先检查结果",0
    with connect(path) as db:
        if stage=="1A" and db.execute("""SELECT 1 FROM direction WHERE reserved_shot=?
                AND state IN ('approval','review')""",(sid,)).fetchone():
            return 0,"等待确认分镜",0
        rendering = db.execute("""SELECT r.phase FROM renders r JOIN jobs j ON j.id=r.job_id
            WHERE j.shot_id=? AND j.state IN ('pending','running','unknown')
            AND r.phase NOT IN ('failed','verified') ORDER BY r.phase='queued' LIMIT 1""",(sid,)).fetchone()
        if db.execute("SELECT 1 FROM jobs WHERE shot_id=? AND state='unknown'",(sid,)).fetchone() and not rendering:
            return 0,"上次提交结果不明，请核对日志",0
        if stage=="3" and not rendering:
            jobs = db.execute("SELECT manual FROM jobs WHERE stage=3 AND shot_id=? AND state='pending'",(sid,)).fetchall()
            if not jobs:
                return 0,"没有可执行的视频任务，请检查首帧和日志",0
            if not any(j[0] for j in jobs) and steps.options(db,sid,"3").get("pause_before_video"):
                return 0,"图片已完成，按播放开始视频",0
            if not db.execute("SELECT 1 FROM ready_video WHERE shot=?",(sid,)).fetchone():
                return mode,video_wait(db,sid) or "等待视频任务恢复，请检查首帧和日志",10
    if rendering or stage=="3":
        import comfy
        result = asyncio.run(comfy.tick(path,shot=sid))
        if result=="verified":
            with connect(path) as db:
                db.execute("BEGIN IMMEDIATE")
                steps.advance(db,sid)
        if result in ("unknown","failed","stalled","frame_unavailable","endpoint_changed"):
            return 0,"渲染中断，请核对日志",0
        if result in ("waiting_local","workspace_waiting","offline","idle","degraded"):
            return mode,("等待工作盘" if result=="workspace_waiting" else "等待可用的工作流、API 或网络连接"),30
        return mode,"正在处理渲染任务",4
    if mode==2:
        return 0,"渲染结束",0
    response = execute(row["project_id"],sid,stage,
                       action(action="mix" if stage=="5" else "run",revision=row["edit_seq"]),
                       expected_version=row["version"])
    result = response["result"]
    if result=="retry_checks":
        return mode,"硬检未过，等待重新合成",10
    if result=="invalid":
        return 0,"模型回复校验未通过，已暂停，请查看报错",0
    if result=="disconnected":
        return 0,"请检查 API 服务连接，再按播放继续",0
    if result in ("approval","invalid","hold","unknown","stale","voice_missing","failed","error") or (
            result=="review" and stage!="4"):
        return 0,{"approval":"等待确认分镜","voice_missing":"请先设置角色音色"}.get(result,response.get("message") or "请检查本步结果和日志"),0
    if result in ("waiting","blocked","busy"):
        return mode,response.get("message") or ("等待工具或额度恢复" if result=="waiting" else "等待前面的任务完成"),60
    if stage=="5":
        return 0,"请检查成片并手动确认",0
    return mode,"继续制作中",2


def turn(path, execute, action):
    with connect(path) as db:
        row=db.execute("""SELECT s.*,a.mode,a.version FROM automation a JOIN shots s ON s.id=a.shot
            JOIN projects p ON p.id=s.project_id WHERE a.mode>0 AND a.due<=unixepoch()
            AND p.deleted_at IS NULL AND (s.status!='STORYBOARD_PENDING' OR NOT EXISTS(
                SELECT 1 FROM direction d JOIN direction prev ON prev.episode=d.episode AND prev.part<d.part
                WHERE d.reserved_shot=s.id AND prev.state!='approved'))
            ORDER BY s.priority,a.due,s.id LIMIT 1""").fetchone()
    if not row:
        return
    try:
        mode,note,delay=advance(path,row,execute,action)
    except HTTPException as exc:
        mode,note,delay=0,str(exc.detail),0
    except Exception as exc:
        log.exception("Automatic step stopped for shot %s",row["id"])
        mode,note,delay=0,"自动制作已暂停，请查看执行日志",0
        with connect(path) as db:
            steps.log(db,row["id"],steps.stage_of(row["status"]),"自动制作","error",
                      steps.failure(exc),steps.clean(str(exc)))
    with connect(path) as db:
        db.execute("""UPDATE automation SET mode=?,note=?,due=unixepoch()+?
            WHERE shot=? AND version=?""",(mode,note,delay,row["id"],row["version"]))


async def watch(path, execute, action):
    while True:
        await asyncio.sleep(2)
        try:
            await asyncio.to_thread(turn,path,execute,action)
        except Exception:
            log.exception("Could not check automatic work")
