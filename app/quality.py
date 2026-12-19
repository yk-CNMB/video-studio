"""First-frame checkpoints. One transaction per completed decision, no I/O inside."""
import json
from typing import Literal

from pydantic import Field

import direction
import story
from db import connect
from steps import limited
from toolchain import canonical

CHECKS = ("reference","physics","anatomy","atmosphere")


class Match(direction.Schema):
    winner: int
    reason: direction.Text


class Check(direction.Schema):
    hard_fault: bool
    reason: direction.Text


class Repair(direction.Schema):
    action: Literal["rewrite","weights","inpaint","camera"]
    instruction: direction.Text
    box: list[int] | None = Field(default=None,min_length=4,max_length=4,
        description="局部重绘时填写左、上、右、下坐标，横纵各按 0 到 1000 计。其他操作留空。")


def asset(db,shot,aid):
    row = db.execute("""SELECT * FROM asset_versions WHERE id=? AND shot_id=? AND asset_type='image'
                     AND cleanup_status='kept'""",(aid,shot)).fetchone()
    if not row:
        raise ValueError("unavailable image")
    return row


def begin(path,shot,count=4):
    if not 2<=count<=8:
        raise ValueError("2 to 8 initial candidates")
    with story.transaction(path) as db:
        active = db.execute("""SELECT id FROM image_runs WHERE shot=?
                            AND phase NOT IN ('passed','review')""",(shot,)).fetchone()
        if active:
            return active[0]
        row = db.execute("SELECT * FROM shots WHERE id=?",(shot,)).fetchone()
        if not row or row["needs_review"] or row["status"] not in ("IMAGE_PENDING","IMAGE_QC_PENDING"):
            raise ValueError("shot not ready")
        snapshot = db.execute("""SELECT c.payload FROM shot_snapshots c JOIN prompt_tasks p
            ON c.shot_id=p.shot AND c.revision=p.snapshot_revision WHERE p.shot=?""",(shot,)).fetchone()
        ctx = json.loads(snapshot[0]) if snapshot else {}
        data = dict(context=ctx,board=json.loads(row["storyboard_json"] or "null"),
                    prompt=json.loads(row["prompt_json"] or "null"),count=count,images=[],checks={},
                    winners=[],repair=None,base=None,attempt=0,best_board=None)
        phase = "generate"
        if row["status"]=="IMAGE_QC_PENDING":
            imported = db.execute("""SELECT id FROM asset_versions WHERE shot_id=? AND asset_type='image'
                                  AND version_no=1""",(shot,)).fetchone()
            if not imported:
                raise ValueError("missing import")
            data["images"]=[asset(db,shot,imported[0])["id"]]
            phase = "check"
        elif not data["prompt"]:
            raise ValueError("missing prompt")
        old = db.execute("""SELECT id FROM asset_versions WHERE shot_id=? AND asset_type='image'
                         AND is_best_so_far=1 AND cleanup_status='kept'""",(shot,)).fetchone()
        from steps import options
        limit = options(db,shot,"2").get("max_qc_rounds",direction.bounds(db))
        if limited(db,shot,"2") and row["qc_round"]>=limit:
            raise ValueError("budget exhausted")
        return db.execute("""INSERT INTO image_runs(shot,phase,round,ceiling,best,data)
            VALUES(?,?,?,?,?,?)""",(shot,phase,row["qc_round"]+1,limit,old[0] if old else None,
                                 canonical(data))).lastrowid


def read(path,run):
    with connect(path) as db:
        row = db.execute("""SELECT r.*,s.needs_review FROM image_runs r JOIN shots s ON r.shot=s.id
                          WHERE r.id=?""",(run,)).fetchone()
        if not row:
            raise KeyError(run)
        return dict(row),json.loads(row["data"])


def grade(db,r,data):
    aid=data["images"][0]
    checks=data["checks"]
    hard_ok=not any(c["hard_fault"] for c in checks.values())
    db.execute("""UPDATE asset_versions SET qc_score=NULL,hard_check_passed=?,qc_feedback_json=?
                  WHERE id=?""",(hard_ok,canonical(checks),aid))
    old=r["best"]
    if old and old!=aid:
        incumbent=asset(db,r["shot"],old)
        old_ok=bool(incumbent["hard_check_passed"])
        if old_ok==hard_ok:
            data.update(duel=True,images=[old,aid])
            return "compare"
        if old_ok:
            aid=old
    return settle(db,r,data,aid)


def settle(db,r,data,aid):
    shot=r["shot"]
    eligible=bool(asset(db,shot,aid)["hard_check_passed"])
    retained=aid==r["best"]
    if not retained:
        db.execute("UPDATE asset_versions SET is_best_so_far=0 WHERE shot_id=? AND asset_type='image'",(shot,))
        if eligible:
            db.execute("UPDATE asset_versions SET is_best_so_far=1 WHERE id=?",(aid,))
        r["best"]=aid
        data["best_board"]=data["board"]
    if not eligible and data.get("reserves"):
        data.update(images=[data["reserves"].pop()],checks={})
        return "check"
    data["reserves"]=[]
    data["streak"]=data.get("streak",0)+1 if retained and r["round"]>1 else 0
    if data["streak"]==3:
        import steps
        steps.log(db,shot,"2","连续三轮没有改善，建议调整机位或提示词","event",{"best":aid,"round":r["round"]})
    db.execute("UPDATE shots SET qc_round=? WHERE id=?",(r["round"],shot))
    best=asset(db,shot,aid)
    capped=limited(db,shot,"2")
    if (r["round"]>=r["ceiling"] if capped else eligible and r["round"]>=2):
        if not best["hard_check_passed"]:
            return "review"
        db.execute("UPDATE asset_versions SET is_final_selected=0 WHERE shot_id=? AND asset_type='image'",(shot,))
        db.execute("UPDATE asset_versions SET is_final_selected=1 WHERE id=?",(best["id"],))
        db.execute("""UPDATE shots SET storyboard_json=coalesce(?,storyboard_json),
                      prompt_json=coalesce(?,prompt_json) WHERE id=?""",
                   (canonical(data["best_board"]) if data["best_board"] else None,best["prompt"],shot))
        return "passed"
    import generation
    if not generation.candidates(db,"repair"):
        if not data["best_board"] or not best["prompt"]:
            return "review"
        data.update(base=aid,repair=None,images=[],checks={},count=1,board=data["best_board"],
                    prompt=json.loads(best["prompt"]))
        r["round"]+=1
        return "generate"
    return "repair"


def move(db,r,data,result):
    step = r["phase"]
    if step=="generate":
        aid = result["asset"]
        asset(db,r["shot"],aid)
        if aid in data["images"] or db.execute("""SELECT 1 FROM qc_reviews WHERE run=? AND step='generate'
                AND json_extract(result,'$.asset')=?""",(r["id"],aid)).fetchone() or aid==data["base"]:
            raise ValueError("duplicate candidate")
        if not db.execute("""UPDATE asset_versions SET prompt=?,seed=?,parent_id=? WHERE id=?
            AND hard_check_passed IS NULL AND is_best_so_far=0 AND is_final_selected=0""",
            (canonical(data["prompt"]) if data["prompt"] else None,str(result["seed"]),data["base"],aid)).rowcount:
            raise ValueError("reviewed asset cannot be reused")
        data["images"].append(aid)
        if len(data["images"]) < data["count"]:
            return "generate"
        return "compare" if len(data["images"])>1 else "check"
    if step=="compare":
        pair = data["images"][:2]
        if result["winner"] not in pair:
            raise ValueError("winner outside pair")
        if data.pop("duel",False):
            return settle(db,r,data,result["winner"])
        # Check the runner-up first if the tournament winner fails hard checks.
        data.setdefault("reserves",[]).append(next(i for i in pair if i!=result["winner"]))
        data["winners"].append(result["winner"])
        del data["images"][:2]
        if len(data["images"])<2:
            data["images"]=data["winners"]+data["images"]
            data["winners"]=[]
        return "check" if len(data["images"])==1 else "compare"
    if step=="check":
        data["checks"][CHECKS[len(data["checks"])]]=result
        return grade(db,r,data) if len(data["checks"])==len(CHECKS) else "check"
    if step=="repair":
        best = asset(db,r["shot"],r["best"])
        data.update(base=r["best"],repair=result,images=[],checks={},count=1,board=data["best_board"] or data["board"],
                    prompt=json.loads(best["prompt"]) if best["prompt"] else None)
        r["round"]+=1
        if result["action"]=="inpaint":
            return "generate"
        if not data["board"]:
            return "review"
        return "camera" if result["action"]=="camera" else "prompt"
    if step=="camera":
        # Restrict the 1A return to camera fields; do not rewrite continuity.
        data["board"].pop("motion_prompt",None)
        data["board"].update(result)
        return "prompt"
    if step=="prompt":
        known={ref["id"] for e in data["context"].get("entities",[]) for ref in e["references"]}
        if any(ref["id"] not in known for ref in result["references"]):
            raise ValueError("unknown reference")
        data["prompt"]=result
        return "generate"
    raise ValueError("terminal run")


def explanation(db,shot):
    r=db.execute("SELECT * FROM image_runs WHERE shot=? ORDER BY id DESC LIMIT 1",(shot,)).fetchone()
    if not r:
        return "找不到审查进度，请检查镜头状态。"
    capped=limited(db,shot,"2")
    prefix=f"第 {r['round']}/{r['ceiling'] if capped else '∞'} 轮 · "
    last=db.execute("SELECT result FROM qc_reviews WHERE run=? ORDER BY revision DESC LIMIT 1",(r["id"],)).fetchone()
    if last and (error:=json.loads(last[0]).get("invalid")):
        return prefix+"模型回复无效，请检查接口格式。"+str(error)[:450]
    if not r["best"]:
        return prefix+"候选检查尚未完成，请检查最近一次模型调用。"
    base=asset(db,shot,r["best"])
    reasons=[x["reason"] for x in json.loads(base["qc_feedback_json"] or "{}").values() if x.get("hard_fault")]
    action="轮次已用完，可提高轮数继续或修改提示词。" if capped and r["round"]>=r["ceiling"] else "请检查修复接口或修改提示词。"
    return prefix+f"版本 {base['version_no']} · #{base['id']}  "+action+" ".join(dict.fromkeys(reasons))


def extend(db,shot,limit):
    run=db.execute("SELECT * FROM image_runs WHERE shot=? ORDER BY id DESC LIMIT 1",(shot,)).fetchone()
    if not run:
        return
    if run["phase"] not in ("passed","review"):
        db.execute("UPDATE image_runs SET ceiling=? WHERE id=?",(limit,run["id"]))
        return
    if run["phase"]!="review" or run["round"]<run["ceiling"] or not run["best"]:
        return
    if limited(db,shot,"2") and limit<=run["round"]:
        return
    if not db.execute("SELECT 1 FROM shots WHERE id=? AND status='IMAGE_REVIEW' AND final_id IS NULL",(shot,)).fetchone():
        return
    r=dict(run)
    data=json.loads(r["data"])
    r["ceiling"]=limit
    phase=settle(db,r,data,r["best"])
    db.execute("UPDATE image_runs SET ceiling=?,phase=?,round=?,revision=revision+1,data=? WHERE id=?",
               (limit,phase,r["round"],canonical(data),r["id"]))
    if phase!="review":
        db.execute("UPDATE shots SET status='IMAGE_PENDING' WHERE id=?",(shot,))
