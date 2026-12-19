"""Identify the saved branch before tracing conditioning and LoRA inputs."""
import json
from collections import deque
from typing import Literal
from pydantic import BaseModel,Field

import story
from db import connect


class Import(BaseModel):
    name: str = Field(min_length=1,max_length=64)
    kind: Literal["image","inpaint","video"]
    graph: dict | None = None
    mapping: dict[str,tuple[str,str]] | None = None
    output: str | None = None


def source(graph,value):
    if isinstance(value,list) and len(value)==2 and isinstance(value[0],str) and value[0] in graph:
        return value[0]


def upstream(graph,start):
    queue=deque([start])
    seen=set()
    while queue:
        key=queue.popleft()
        if not key or key in seen:
            continue
        seen.add(key)
        yield key
        for value in graph[key]["inputs"].values():
            link=source(graph,value)
            if link:
                queue.append(link)


def detect(graph,kind):
    outputs=[i for i,n in graph.items() if n["class_type"] in
             (("SaveImage","SaveImageWebsocket","Image Save","Save Image") if kind!="video"
              else ("SaveVideo","VHS_VideoCombine","SaveAnimatedWEBP","SaveWEBM"))]
    if len(outputs)!=1:
        outputs=[i for i in outputs if graph[i]["inputs"].get("filename_prefix")=="video_studio/t2i"]
    if len(outputs)!=1:
        raise ValueError("没有找到唯一成品出口，请在高级设置中指定保存位置")
    output=outputs[0]
    branch=list(upstream(graph,output))
    samplers=[i for i in branch if "sampler" in graph[i]["class_type"].lower()
              and any(f in graph[i]["inputs"] for f in ("seed","noise_seed","sampler_name","guider"))]
    if samplers:
        # Follow latent inputs back to the first pass, before hires or face detail.
        first=samplers[0]
        visited=set()
        while first not in visited:
            visited.add(first)
            start=source(graph,graph[first]["inputs"].get("latent_image"))
            earlier=next((x for x in upstream(graph,start) if x in samplers),None)
            if not earlier:
                break
            first=earlier
        ordered=list(upstream(graph,first))
    else:
        ordered=branch
    mapping={}
    def scalar(keys,fields,types):
        for i in keys:
            for field in fields:
                if type(graph[i]["inputs"].get(field)) in types:
                    return (i,field)
    seed=scalar(ordered,("seed","noise_seed"),(int,))
    if seed:
        mapping["seed"]=seed
    for role in ("positive","negative"):
        for i in ordered:
            node=graph[i]["inputs"]
            if role not in node:
                continue
            origin=source(graph,node[role])
            if isinstance(node[role],str):
                slot=(i,role)
            else:
                slot=scalar(upstream(graph,origin),("text","prompt","string"),(str,))
            if slot:
                mapping[role]=slot
                break
    if "positive" not in mapping:
        slot=scalar(ordered,("positive_prompt","prompt"),(str,))
        if slot:
            mapping["positive"]=slot
    images=[i for i in branch if graph[i]["class_type"]=="LoadImage" and isinstance(graph[i]["inputs"].get("image"),str)]
    if len(images)==1:
        if kind in ("video","inpaint"):
            mapping["image"]=(images[0],"image")
        elif any(graph[i]["class_type"]=="MaskToSEGS" for i in branch):
            raise ValueError("这是局部重绘工作流。请在局部重绘中导入")
        else:
            mapping["reference"]=(images[0],"image")
    required={"image","seed"} if kind=="video" else {"positive","seed"}
    if kind=="inpaint":
        required.add("image")
    if not required<=mapping.keys() or len(set(mapping.values()))!=len(mapping):
        raise ValueError("无法确定提示词、首帧或种子，请在高级设置中指定")
    return mapping,output


def install(app,path):
    @app.get("/imports")
    def imports():
        with connect(path) as db:
            return [dict(r) for r in db.execute("SELECT id,name,kind,slots,output FROM workflow_imports ORDER BY id DESC")]

    @app.post("/imports")
    def add(item:Import):
        import plugins,local_image
        raw=item.graph
        if not raw:
            raise ValueError("请选择工作流")
        graph=raw.get("prompt") if isinstance(raw.get("prompt"),dict) and "class_type" not in raw["prompt"] else raw
        if not graph or "nodes" in graph or not all(isinstance(n,dict) and isinstance(n.get("class_type"),str)
              and isinstance(n.get("inputs"),dict) and isinstance(n.get("_meta",{}),dict) for n in graph.values()):
            raise ValueError("需要 ComfyUI 的 API 格式 JSON，请使用「导出 API 格式」")
        if item.output and item.mapping:
            mapping,output=item.mapping,item.output
        else:
            mapping,output=detect(graph,item.kind)
        plugins.validate(plugins.Graph(name=item.name,node=0,kind=item.kind,graph=graph,mapping=mapping,output=output))
        slots=sum("lora_name" in c["fields"] for c in local_image.controls(graph).values())
        with story.transaction(path) as db:
            uid=db.execute("""INSERT INTO workflow_imports(name,kind,graph,mapping,output,slots)
                VALUES(?,?,?,?,?,?)""",(item.name,item.kind,json.dumps(graph),json.dumps(mapping),output,slots)).lastrowid
        return dict(id=uid,slots=slots,message=f"已导入，识别到 {slots} 个 LoRA 槽位，请点编辑")

    @app.delete("/imports/{uid}")
    def remove(uid:int):
        with story.transaction(path) as db:
            db.execute("DELETE FROM workflow_imports WHERE id=?",(uid,))
