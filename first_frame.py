import prompt_rules
"""Advance one image-generation, tournament, review or repair checkpoint."""
import hashlib
import seeds
import json

import model_context, generation
import direction
import quality as q
import story
from db import connect
from toolchain import canonical,dispatch


class Camera(direction.Schema):
    framing: direction.Text
    camera: direction.Text


SCHEMAS = {"compare":q.Match,"check":q.Check,"repair":q.Repair,
           "camera":Camera,"prompt":direction.Prompt}
KINDS = {"compare":"vision","check":"vision","repair":"repair",
         "camera":"storyboard","prompt":"prompt"}


def request(db,r,d):
    step = r["phase"]
    inputs = dict(shot=r["shot"],round=r["round"])
    if step=="generate":
        seed = seeds.bounded(int(hashlib.sha256(f'{r["id"]}/{r["round"]}/{len(d["images"])}'.encode()).hexdigest()[:15],16))
        prompt = d["prompt"] or {}
        inputs.update(values={"seed":seed,"positive":prompt.get("positive",""),
                              "negative":prompt.get("negative","")},prompt=prompt,
                      repair=d["repair"],base=d["base"])
        kind = "inpaint" if (d["repair"] or {}).get("action")=="inpaint" else "image"
        return kind,inputs
    inputs.update(board=d["board"],context=d["context"],task=step,
                  schema=SCHEMAS[step].model_json_schema(),
                  tier="flagship" if step in ("repair","camera") else "light")
    if step in ("compare","check","repair"):
        ids = d["images"][:2] if step=="compare" else [r["best"] if step=="repair" else d["images"][0]]
        inputs["images"] = [{"id":aid,"file":q.asset(db,r["shot"],aid)["file_path"]} for aid in ids]
        for image in inputs["images"]:
            actual=model_context.actual(db,r["shot"],image["id"])
            if actual:
                image["generator"]=actual
    if step=="compare":
        inputs["instruction"]="两图直接对决，逐项比较与分镜和角色设定的一致性、构图、解剖及光影。如果两张都有硬伤，优先保留更忠实于情节、修改范围更小的修复底图；没有明确改善时保留第一张。winner 填胜图的实际 id，reason 说明胜负依据。"
    if step=="check":
        inputs["instruction"]="仅核查当前维度，依据首帧可见事实判断。不要把结束状态当成首帧要求。无法观察的细节标记为不确定，不能臆测成硬伤。只有与明确设定矛盾或明显影响叙事的可见错误才算硬伤。"
        inputs["criterion"]=q.CHECKS[len(d["checks"])]
    if step=="repair":
        best = q.asset(db,r["shot"],r["best"])
        inputs["instruction"]="若选 inpaint，在最佳原图中定位一个缺陷，用 box 给出左上右下四个整数，横纵均归一化到 0–1000，宽高至少 30，面积不超过 60%。instruction 写出可直接用于局部重绘的完整正向提示词。"
        inputs["instruction"]+=prompt_rules.REPAIR
        inputs["history"]=[json.loads(row[0]) for row in db.execute("SELECT result FROM qc_reviews WHERE run=? AND step='repair' ORDER BY revision DESC LIMIT 3",(r["id"],))]
        inputs.update(checks=json.loads(best["qc_feedback_json"]),last_checks=d["checks"],
                      strategies=["rewrite","weights","camera","inpaint"] if d["board"] else ["inpaint"])
        if d["board"] and not generation.candidates(db,"inpaint"):
            inputs["strategies"].remove("inpaint")
        inputs["instruction"]+="只能使用 strategies 列出的策略。"
    if step in ("camera","prompt"):
        inputs["feedback"]=d["repair"]
        inputs["instruction"]="重新组织完整提示词和权重，不追加补丁词" if step=="prompt" else "仅调整景别及机位"
        if step=="prompt":
            inputs["instruction"]+=prompt_rules.FRAME+prompt_rules.REPAIR
            inputs["previous_prompt"]=d["prompt"]
            inputs["faults"]={k:c["reason"] for k,c in json.loads(q.asset(db,r["shot"],r["best"])["qc_feedback_json"]).items() if c["hard_fault"]}
        if d["repair"]["action"]=="weights" and d["prompt"]:
            inputs["weights"]={k:d["prompt"][k] for k in ("loras","references")}
    return KINDS[step],inputs


def generated(db,receipt,shot,key):
    prefix,_,value = receipt.partition("/")
    if prefix=="asset":
        return q.asset(db,shot,int(value))["id"]
    if prefix!="job":
        raise ValueError("unrecognized image receipt")
    job = db.execute("SELECT state FROM jobs WHERE id=? AND shot_id=? AND task_key=? AND stage=2",
                     (int(value),shot,key)).fetchone()
    if not job or job[0] in ("failed","cancelled"):
        raise ValueError("unavailable image job")
    if job[0]!="done":
        return None
    row = db.execute("""SELECT id FROM asset_versions WHERE shot_id=? AND asset_type='image'
          AND json_extract(sources_json,'$.job_id')=?""",(shot,int(value))).fetchone()
    if not row:
        raise ValueError("missing completed asset")
    return row[0]


def status(db,r,phase):
    state = {"passed":"VIDEO_PENDING","review":"IMAGE_REVIEW","waiting":"IMAGE_WAITING",
             "generate":"IMAGE_PENDING"}.get(phase,"IMAGE_QC_PENDING")
    db.execute("UPDATE shots SET status=?,updated_at=unixepoch() WHERE id=?",(state,r["shot"]))


async def advance(path,run,tools):
    r,data = q.read(path,run)
    step = r["phase"]
    if step in ("passed","review") or r["needs_review"]:
        return "review" if r["needs_review"] else step
    key = f'image/{run}/{r["revision"]}'
    with connect(path) as db:
        kind,inputs = request(db,r,data)
    result = await dispatch(path,kind,key,inputs,tools)
    with story.transaction(path) as db:
        if not db.execute("""SELECT 1 FROM image_runs r JOIN shots s ON r.shot=s.id
            WHERE r.id=? AND r.revision=? AND s.needs_review=0""",(run,r["revision"])).fetchone():
            return "stale"
        if result.state!="submitted":
            status(db,r,"waiting" if result.state=="waiting" else "review")
            return result.state
        db.execute("SAVEPOINT apply_step")
        try:
            if step=="generate":
                aid = generated(db,result.receipt,r["shot"],key)
                if aid is None:
                    return "rendering"
                hints,applied=model_context.read(db,kind,key)
                if hints:
                    db.execute("UPDATE asset_versions SET sources_json=json_set(sources_json,'$.generator',json(?)) WHERE id=?",
                               (canonical(hints),aid))
                if applied:
                    data["prompt"]=applied
                output = dict(asset=aid,seed=inputs["values"]["seed"])
            else:
                output = SCHEMAS[step].model_validate_json(result.receipt).model_dump()
                if step=="repair" and output["action"] not in inputs["strategies"]:
                    raise ValueError("unsupported repair")
                if step=="repair" and output["action"]=="inpaint" and any(s.family=="local" and hasattr(tools.get(("inpaint","local",s.target)),"graph") for s in generation.candidates(db,"inpaint")):
                    import local_image
                    local_image.validate_box(output.get("box"))
            if step=="prompt":
                model_context.remember(db,r["shot"],key,output)
            phase = q.move(db,r,data,output)
            data["attempt"]=0
        except ValueError as exc:
            db.execute("ROLLBACK TO apply_step")
            data = json.loads(r["data"])
            data["attempt"]+=1
            import responses_studio
            output = {"invalid":responses_studio.invalid(db,r["shot"],"2",r["revision"],exc,result.receipt)}
            phase = "review" if step=="generate" or data["attempt"]>=3 else step
        db.execute("RELEASE apply_step")
        db.execute("INSERT INTO qc_reviews(run,revision,round,step,inputs,result) VALUES(?,?,?,?,?,?)",
                   (run,r["revision"],inputs["round"],step,canonical(inputs),canonical(output)))
        db.execute("""UPDATE image_runs SET revision=revision+1,phase=?,round=?,best=?,
            data=?,updated_at=unixepoch() WHERE id=?""",(phase,r["round"],r["best"],canonical(data),run))
        status(db,r,phase)
        if phase=="passed":
            from video import plan
            plan(db,r["shot"])
        return phase
