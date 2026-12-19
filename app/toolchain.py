"""Trusted in-process integrations. Never load code or shell commands from a preset."""
import asyncio
from responses_studio import unwrap
import hashlib
import json
from uuid import uuid4
from dataclasses import dataclass

import generation
import operations
import steps
import renders
from db import connect


class MeteredText(str):
    def __new__(cls,value,tokens):
        if not isinstance(value,str):
            raise ValueError("模型未返回文字")
        obj=super().__new__(cls,value)
        obj.tokens=tokens
        return obj


def canonical(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":"))


def save_preset(path,name,profile):
    allowed = {"style","storyboard_instruction","prompt_instruction","voice","language"}
    if not name.strip() or not profile or profile.keys()-allowed or not all(
            isinstance(v,str) for v in profile.values()):
        raise ValueError("invalid creative preset")
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        rev = db.execute("SELECT coalesce(max(revision),0)+1 FROM director_presets WHERE name=?",
                         (name,)).fetchone()[0]
        db.execute("INSERT INTO director_presets VALUES (?,?,?)",(name,rev,canonical(profile)))
        return name,rev


@dataclass(frozen=True)
class Result:
    state: str
    receipt: str | None = None


def existing(db,kind,key,digest):
    row = db.execute("SELECT * FROM tool_runs WHERE kind=? AND task_key=?",(kind,key)).fetchone()
    if row:
        if digest != row["input_hash"]:
            raise ValueError("changed request requires new task key")
        return Result("unknown" if row["state"]=="submitting" else row["state"],unwrap(row["receipt"]) if kind in ("storyboard","prompt","repair","vision","listening") else row["receipt"])


class NotAccepted(Exception):
    """Adapter confirms the request was rejected before execution (e.g. quota)."""


async def dispatch(path, kind, key, inputs, adapters, preset=None, *,review_shot=None,review_file=None):
    """Choose before constructing a provider request. Receipts are opaque result/queue IDs."""
    name,rev = preset or (None,None)
    with connect(path) as db:
        profile = {}
        if preset:
            row = db.execute("SELECT profile FROM director_presets WHERE name=? AND revision=?",preset).fetchone()
            if not row:
                raise ValueError("missing preset revision")
            profile = json.loads(row[0])
        digest = hashlib.sha256(canonical([inputs,preset,profile]).encode()).hexdigest()
        previous = existing(db,kind,key,digest)
        if previous:
            return previous
        # Legacy v23 format retries can reuse the exact same first request.
        if kind in ("storyboard","prompt") and key.endswith("/2") and "type=json_invalid" in (inputs.get("feedback") or ""):
            original=hashlib.sha256(canonical([dict(inputs,feedback=""),preset,profile]).encode()).hexdigest()
            cached=db.execute("""SELECT receipt FROM tool_runs WHERE kind=? AND task_key=?
                AND input_hash=? AND state='submitted'""",(kind,key[:-1]+"1",original)).fetchone()
            if cached and cached[0].strip().startswith(chr(96)*3) and unwrap(cached[0])!=cached[0].strip():
                if steps.scope.get():
                    sid,stage=steps.scope.get()
                    steps.log(db,sid,stage,"复用历史回复","event",dict(task=key,source=key[:-1]+"1"))
                return Result("submitted",unwrap(cached[0]))
        import screening,model_context
        stage=screening.TASK.get(inputs.get("task")) if kind in ("vision","listening") else None
        policy=screening.config(db,stage) if stage else None
        hints=inputs.get("targets") or (model_context.targets(db) if kind in ("storyboard","prompt","repair","vision","listening") else {})
    if kind=="prompt" and "targets" not in inputs and hints.get("image"):
        preferred=await generation.choose(path,"image",adapters)
        if preferred:
            with connect(path) as db:
                hints["image"]=model_context.describe(db,"image",preferred,adapters["image",preferred.family,preferred.target])
    prepared=inputs
    if hints and kind in ("storyboard","prompt","repair","vision","listening"):
        prepared=dict(inputs,targets=hints)
        if "targets" not in inputs:
            prepared["instruction"]=inputs.get("instruction","")+"\n"+model_context.GUIDE
    if kind in ("prompt","repair"):
        import prompt_rules
        target=hints.get("inpaint" if kind=="repair" else "image") or hints.get("image") or {}
        prepared=dict(prepared,instruction=prepared.get("instruction","")+prompt_rules.visual_guide(target))
    if policy and policy["auto"]:
        import routing
        try:
            receipt=await screening.automatic(path,review_shot or inputs["shot"],stage,policy,prepared,review_file)
        except routing.ProvidersUnavailable:
            return Result("waiting")
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            previous=existing(db,kind,key,digest)
            if previous:
                return previous
            db.execute("""INSERT INTO tool_runs(task_key,kind,source,route,input_hash,state,receipt)
                        VALUES(?,?,?,0,?,'submitted',?)""",(key,kind,"review/"+stage,digest,receipt))
        return Result("submitted",receipt)
    source = await generation.choose(path,kind,adapters)
    if not source:
        if steps.scope.get():
            sid,stage=steps.scope.get()
            with connect(path) as db:
                options=generation.candidates(db,kind)
                unavailable=[]
                for candidate in options:
                    adapter=adapters.get((kind,candidate.family,candidate.target))
                    unavailable.append(getattr(adapter,"wait_reason",None) or (
                        "本地工作流未配置" if candidate.family=="local" and adapter is None else
                        "接口未配置或尚未就绪" if candidate.family=="api" else "连接超时或本地工具未就绪"))
                reason="；".join(dict.fromkeys(unavailable)) or "没有可选工具。请检查启用状态、优先级、冷却和每日上限。"
                prior=db.execute("""SELECT error_message,created_at>=unixepoch()-600 FROM step_logs
                    WHERE shot_id=? AND stage=? AND action=? ORDER BY id DESC LIMIT 1""",(sid,stage,kind)).fetchone()
                if not prior or not prior[1] or prior[0]!=reason:
                    steps.log(db,sid,stage,kind,"waiting",dict(task=key),reason)
        return Result("waiting")
    identity = f"{source.family}/{source.target}"
    adapter = adapters[kind,source.family,source.target]
    if isinstance(adapter,ComfyQueue) and adapter.kind != kind:
        raise ValueError("workflow stage mismatch")
    if kind == "video" and not isinstance(adapter,generation.Demo):
        raise ValueError("video must pass through the gated render queue")
    if isinstance(adapter,ComfyQueue) and adapter.path != path:
        raise ValueError("wrong project database")
    if kind in ("image","inpaint","tts"):
        with connect(path) as db:
            hints={kind:model_context.describe(db,kind,source,adapter)}
        if kind in ("image","inpaint"):
            prepared=await model_context.adapt(path,kind,inputs,hints[kind],adapters)
            if prepared is None:
                return Result("waiting")
        elif hints[kind].get("model"):
            prepared=dict(inputs,targets=hints)
            if review_shot:
                with connect(path) as db:
                    request=model_context.rewrite_request(db,review_shot,"tts",hints[kind],inputs)
                guidance=await model_context.rewrite(path,request,adapters)
                if guidance:
                    prepared["emotion"]=guidance
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        previous = existing(db,kind,key,digest)
        if previous:
            return previous
        if source not in generation.candidates(db,kind):
            return Result("waiting")
        run = db.execute("""INSERT INTO tool_runs(task_key,kind,source,route,input_hash,
            preset_name,preset_revision,state) VALUES(?,?,?,?,?,?,?,'submitting')""",
            (key,kind,identity,source.route,digest,name,rev)).lastrowid
        if hints:
            applied=prepared.get("prompt") if kind in ("image","inpaint") else None
            db.execute("INSERT INTO model_runs VALUES(?,?,?)",(run,canonical(hints),canonical(applied) if applied else None))
    usage_key = f"tool/{kind}/{uuid4().hex}"
    if source.family == "api" and not operations.reserve(path,source.target,usage_key):
        with connect(path) as db:
            db.execute("DELETE FROM tool_runs WHERE id=? AND state='submitting'",(run,))
        return Result("waiting")
    receipt = None
    state = "unknown"
    import time
    started=time.monotonic()
    failure=None
    declined = False
    try:
        # Adapters own execution time. Only network requests have a 30-second ceiling.
        async with asyncio.timeout(30 if source.family=="api" else None):
            reply = await adapter.submit(source,key,{"inputs":prepared,"preset":profile})
        if not isinstance(reply,str) or not reply:
            raise ValueError("empty receipt")
        receipt,state = reply,"submitted"
    except TimeoutError as exc:
        failure=exc
        if source.family=="api":
            import routing
            with connect(path) as db:
                node=db.execute("SELECT * FROM api_providers WHERE id=?",(source.target,)).fetchone()
            if node:
                routing.cooldown(path,node,None)
        if source.family=="api" and kind in ("storyboard","prompt","repair","vision","listening"):
            declined=True
        else:
            raise
    except NotAccepted as exc:
        failure=exc.__cause__ or exc
        declined = True
    except Exception as exc:
        failure=exc
        raise
    finally:
        if source.family=="api":
            operations.record(path,usage_key,tokens=getattr(receipt,"tokens",None),uncertain=state=="unknown" and not declined)
        with connect(path) as db:
            if declined:
                db.execute("DELETE FROM tool_runs WHERE id=? AND state='submitting'",(run,))
                table = "generation_routes" if source.family=="local" else "api_providers"
                db.execute(f"""UPDATE {table} SET cooldown_until=max(cooldown_until,unixepoch()+30)
                              WHERE id=?""",(source.route if source.family=="local" else source.target,))
            else:
                db.execute("UPDATE tool_runs SET state=?,receipt=? WHERE id=?",(state,receipt,run))
            if steps.scope.get():
                sid,stage=steps.scope.get()
                details=dict(task=key,targets=hints,ms=round(1000*(time.monotonic()-started)),cooldown=declined)
                if failure:
                    details.update(steps.failure(failure))
                node=db.execute("SELECT provider,model_name,cooldown_until FROM api_providers WHERE id=?" if source.family=="api"
                    else "SELECT name,NULL,cooldown_until FROM compute_nodes WHERE id=?",(source.target,)).fetchone()
                details["cooldown_until"]=node[2] if node else None
                steps.log(db,sid,stage,kind,"error" if failure else state,details,
                          (str(failure) or type(failure).__name__) if failure else None,
                          node[0] if node else identity,node[1] if node else None)
            db.execute("INSERT INTO generation_history(task_key,kind,source,outcome) VALUES(?,?,?,?)",
                       (key,kind,identity,"declined" if declined else state))
    if declined:
        remaining = dict(adapters)
        remaining.pop((kind,source.family,source.target))
        next_result=await dispatch(path,kind,key,inputs,remaining,preset)
        if next_result.state=="waiting" and "浏览器执行器" in str(failure):
            return Result("disconnected")
        return next_result
    return Result(state,unwrap(receipt) if kind in ("storyboard","prompt","repair","vision","listening") else receipt)


class ComfyQueue:
    """One trusted graph per compatible node. Only mapped inputs cross the boundary."""
    def __init__(self,path,kind,graph,mapping,output):
        if kind not in ("image","inpaint"):
            raise ValueError("invalid render stage")
        self.path,self.kind,self.graph,self.mapping,self.output = path,kind,graph,mapping,output

    async def ready(self,source):
        if source.family != "local":
            return False
        from comfy import node_url
        import aiohttp
        from comfy import request
        async with aiohttp.ClientSession(trust_env=False) as session:
            try:
                queue = await request(session,node_url(source)+"/queue")
                busy=bool(queue["queue_running"] or queue["queue_pending"])
                self.wait_reason="ComfyUI 正在执行其他任务，队列空闲后继续。" if busy else None
                return not busy
            except (aiohttp.ClientError,KeyError,ValueError) as exc:
                self.wait_reason=steps.clean("服务端无法读取 ComfyUI 队列 · "+type(exc).__name__+" · "+str(exc))[:500]
                return False

    async def submit(self,source,task_key,inputs):
        params = inputs["inputs"]
        graph = renders.build(self.graph,self.mapping,params["values"])
        job = renders.enqueue(self.path,task_key,params["shot"],2,
                              graph,self.output,node=source.target)
        return f"job/{job}"


class FunctionTool:
    """Wrap a trusted async Python integration such as a local prompt or TTS tool."""
    def __init__(self, submit, ready=None):
        self._submit,self._ready = submit,ready

    async def ready(self,source):
        return await self._ready(source) if self._ready else True

    async def submit(self,source,task_key,inputs):
        if source.family=="api":
            async with asyncio.timeout(30):
                return await self._submit(source,task_key,inputs)
        return await self._submit(source,task_key,inputs)
