"""Only user-activated API-format graphs and configured providers can run."""
import json
import local_image
from typing import Literal
from pydantic import BaseModel,Field
from fastapi import HTTPException
import generation,renders,story,toolchain
from db import connect


class Graph(BaseModel):
    name:str=Field(min_length=1,max_length=64)
    node:int
    kind:Literal["image","inpaint","video"]
    graph:dict[str,dict]
    mapping:dict[str,tuple[str,str]]
    output:str


def validate(item):
    required={"image","seed"} if item.kind=="video" else {"positive","seed"}
    if item.kind=="inpaint":
        required.add("image")
        image=item.mapping.get("image",("",))[0]
        if not any([image,1] in n.get("inputs",{}).values() for n in item.graph.values() if isinstance(n.get("inputs"),dict)):
            raise ValueError("重绘工作流必须使用 LoadImage 的蒙版输出")
    allowed=required|({"duration_ms","positive","negative","camera","action"} if item.kind=="video"
                      else {"negative","reference","tail","lora","weight"})
    if not required<=item.mapping.keys()<=allowed or item.output not in item.graph:
        raise ValueError("请绑定必填参数和输出节点")
    if len(set(item.mapping.values()))!=len(item.mapping):
        raise ValueError("同一输入不能重复绑定")
    if len(json.dumps(item.graph))>2000000 or any(not isinstance(n.get("inputs"),dict) or
            any(k.lower() in ("api_key","token","password","secret","authorization") for k in n["inputs"]) for n in item.graph.values()):
        raise ValueError("工作流过大、含凭据或非 API 格式")
    try:
        renders.build(item.graph,item.mapping,dict.fromkeys(item.mapping,0))
    except (ValueError,TypeError,KeyError) as exc:
        raise ValueError("请选择可填写的输入，不能选节点之间的连线") from exc


class ImageGraph(toolchain.ComfyQueue):
    async def submit(self,source,key,inputs):
        from comfy import upload_reference
        p=inputs["inputs"]
        prompt=p["prompt"]
        vals=p["values"].copy()
        refs=prompt.get("references",[])
        loras=prompt.get("loras",[])
        if self.graph[self.output].get("_meta",{}).get("studio_panel") and "lora" not in self.mapping:
            loras=[]
        if len(refs)>1 or len(loras)>1 or (refs and "reference" not in self.mapping) or (loras and "lora" not in self.mapping):
            raise toolchain.NotAccepted("工作流需要匹配参考图和 LoRA")
        if refs:
            with connect(self.path) as db:
                if not db.execute("""SELECT 1 FROM entity_references e JOIN world_bible b ON b.id=e.entity_id
                      JOIN shots s ON s.project_id=b.project_id WHERE s.id=? AND e.id=?""",
                      (p["shot"],refs[0]["id"])).fetchone():
                    raise ValueError("参考图不属于当前项目")
            vals["reference"]=await upload_reference(self.path,refs[0]["id"],source.target)
        slot="tail" if "tail" in self.mapping else "reference" if not refs and "reference" in self.mapping else None
        if slot and p.get("shot"):
            import asyncio,comfy,director_tools
            data=await asyncio.to_thread(director_tools.tail_frame,self.path,p["shot"])
            if data:
                vals[slot]=await comfy.upload_tail(self.path,source.target,data)
        if loras:
            vals.update(lora=loras[0]["name"],weight=loras[0]["weight"])
        mapping={k:v for k,v in self.mapping.items() if k in vals}
        graph=renders.build(self.graph,mapping,{k:vals[k] for k in mapping})

        job=renders.enqueue(self.path,key,p["shot"],2,graph,self.output,node=source.target)
        return f"job/{job}"


def registry(path,custom):
    import director,media_api
    tools=director.text_tools(path)
    with connect(path) as db:
        for w in db.execute("SELECT * FROM workflows WHERE kind='image' AND active=1"):
            tools["image","local",w["node"]]=ImageGraph(path,"image",json.loads(w["graph"]),json.loads(w["mapping"]),w["output"])
        for w in db.execute("SELECT * FROM workflows WHERE kind='inpaint' AND active=1"):
            tools["inpaint","local",w["node"]]=local_image.LocalRepair(path,None,w)
        for row in db.execute("""SELECT * FROM api_providers WHERE enabled
            AND stage IN ('tts','image','inpaint','vision','repair','listening')"""):
            tools[row["stage"],"api",row["id"]]=media_api.adapter(path,dict(row))
    tools.update(custom)
    return tools


def install(app,path,rows):
    import connections, workflow_imports
    connections.install(app,path)
    workflow_imports.install(app,path)
    local_image.install(app,path)
    @app.get("/workflows")
    def workflows():
        return rows("SELECT id,name,kind,node,active,output FROM workflows ORDER BY id DESC")

    @app.post("/workflows")
    def create(item:Graph):
        validate(item)
        with story.transaction(path) as db:
            if not db.execute("SELECT 1 FROM compute_nodes WHERE id=?",(item.node,)).fetchone():
                raise HTTPException(404,"本地电脑不存在")
            result=db.execute("""INSERT OR IGNORE INTO workflows(name,kind,node,graph,mapping,output)
                VALUES(?,?,?,?,?,?)""",(item.name,item.kind,item.node,toolchain.canonical(item.graph),
                                    toolchain.canonical(item.mapping),item.output))
            if not result.rowcount:
                raise HTTPException(409,"已有同名工作流")
            return dict(id=result.lastrowid)

    @app.delete("/workflows/{uid}")
    def delete_workflow(uid:int):
        with story.transaction(path) as db:
            w=db.execute("SELECT * FROM workflows WHERE id=?",(uid,)).fetchone()
            if not w:
                raise HTTPException(404,"预设不存在")
            if w["active"] and w["kind"]=="video":
                db.execute("DELETE FROM video_workflows WHERE node=? AND graph=? AND mapping=?",
                           (w["node"],w["graph"],w["mapping"]))
            if w["active"] and w["kind"]=="inpaint":
                db.execute("""UPDATE workflows SET graph=json_set(graph,'$."'||output||'"._meta.studio_mask',0)
                         WHERE node=? AND kind='image' AND active AND output='13'""",(w["node"],))
            db.execute("DELETE FROM workflows WHERE id=?",(uid,))
            return {"message":"已删除预设，原始模板和已提交的任务保留"}

    @app.put("/workflows/{uid}")
    def activate(uid:int):
        with story.transaction(path) as db:
            w=db.execute("SELECT * FROM workflows WHERE id=?",(uid,)).fetchone()
            if not w:
                raise HTTPException(404)
            db.execute("UPDATE workflows SET active=0 WHERE node=? AND kind=?",(w["node"],w["kind"]))
            db.execute("UPDATE workflows SET active=1 WHERE id=?",(uid,))
            db.execute("""INSERT INTO generation_routes(kind,node_id,priority)
                       VALUES(?,?,100) ON CONFLICT(kind,node_id) DO UPDATE SET enabled=1""",(w["kind"],w["node"]))
            if w["kind"]=="video":
                db.execute("""INSERT INTO video_workflows(node,graph,mapping,output) VALUES(?,?,?,?)
                 ON CONFLICT(node) DO UPDATE SET graph=excluded.graph,mapping=excluded.mapping,
                 output=excluded.output,revision=revision+1""",tuple(w[k] for k in ("node","graph","mapping","output")))

    @app.get("/readiness")
    def readiness():
        import os
        tools=registry(path,app.state.adapters)
        result={}
        with connect(path) as db:
            for kind, in db.execute("SELECT kind FROM generation_policy"):
                available=[]
                for s in generation.candidates(db,kind):
                    if kind=="video":
                        if s.family=="local" and not db.execute("SELECT 1 FROM video_workflows WHERE node=?",(s.target,)).fetchone():
                            continue
                    elif (kind,s.family,s.target) not in tools:
                        continue
                    if s.family=="api":
                        ref=db.execute("SELECT api_key_ref FROM api_providers WHERE id=?",(s.target,)).fetchone()[0]
                        if ref and not os.getenv(ref):
                            continue
                    available.append([s.family,s.target])
                result[kind]=available
        import screening
        review_ready=[n["id"] for n in screening.pool(path,None) if
                      not n["api_key_ref"] or os.getenv(n["api_key_ref"])]
        return dict(routes=result,review_ready=review_ready,separator=app.state.separator is not None)
