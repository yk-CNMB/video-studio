import asset_names
"""User-provided image workflows and masked repair."""
import asyncio
import hashlib
import json
import re
from ipaddress import IPv4Address

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field

import diagnostics, renders, story, toolchain, workspace
from db import connect


class Address(BaseModel):
    ip: IPv4Address
    port: int = Field(default=8188, ge=1, le=65535)

    def host(self):
        from generation import comfy_endpoint
        return comfy_endpoint({"comfyui_ip":self.ip,"comfyui_port":self.port})


class Setup(Address):
    workflow: int
    values: dict[str, dict[str, str | int | float]]
    mask: bool = False
    name: str = Field(default="本地生图",min_length=1,max_length=42)


LIMITS = {"width":(256,4096), "height":(256,4096), "strength_model":(-10,10),
          "strength_clip":(-10,10), "scale_by":(1,4), "steps":(1,150), "cfg":(0,40)}
FIELDS = {"LoraLoader":("lora_name","strength_model","strength_clip"),
          "LoraLoaderModelOnly":("lora_name","strength_model"),
          "EmptyLatentImage":("width","height"), "EmptySD3LatentImage":("width","height"),
          "LatentUpscaleBy":("scale_by",), "KSampler":("steps","cfg")}


def controls(graph):
    result={}
    for key,node in graph.items():
        kind=node["class_type"]
        fields={k:node["inputs"][k] for k in FIELDS.get(kind,())
                if type(node["inputs"].get(k)) in (int,float,str)}
        if fields:
            result[key]=dict(type=kind,title=node.get("_meta",{}).get("title") or kind,fields=fields)
        if kind=="Power Lora Loader (rgthree)":
            for slot,x in node["inputs"].items():
                if isinstance(x,dict) and isinstance(x.get("lora"),str) and type(x.get("strength")) in (int,float):
                    fields=dict(lora_name=x["lora"],strength_model=x["strength"] if x.get("on",True) else 0)
                    if type(x.get("strengthTwo")) in (int,float):
                        fields["strength_clip"]=x["strengthTwo"] if x.get("on",True) else 0
                    result[f"{key}:{slot}"]=dict(type=kind,title="LoRA",fields=fields,parent=key,slot=slot)
    return result


def read(db,uid):
    if not uid:
        raise ValueError("请先导入工作流")
    table="workflow_imports" if uid<0 else "workflows"
    row=db.execute(f"SELECT * FROM {table} WHERE id=?",(abs(uid),)).fetchone()
    if not row:
        raise HTTPException(404,"找不到生图工作流")
    return dict(kind=row["kind"],graph=json.loads(row["graph"]),mapping=json.loads(row["mapping"]),output=row["output"])


def configure(data,item):
    g=data["graph"]
    fields=controls(g)
    if set(fields)!=set(item.values):
        raise ValueError("工作流已变化，请重新打开")
    for key,entry in fields.items():
        values=item.values[key]
        if values.keys()!=entry["fields"].keys():
            raise ValueError("参数不匹配")
        for field,x in values.items():
            if field=="lora_name":
                if not isinstance(x,str) or not x.strip() or len(x)>512 or ".." in x or x.startswith(("/","\\","http:","https:")):
                    raise ValueError("请选择有效的 LoRA 文件")
            else:
                lo,hi=LIMITS[field]
                if not isinstance(x,(float,int)) or not lo<=x<=hi:
                    raise ValueError("参数超出范围")
                if field in ("width","height","steps") and (int(x)!=x or (field!="steps" and x%8)):
                    raise ValueError("尺寸必须是 8 的倍数，步数必须是整数")
            if "slot" in entry:
                slot=g[entry["parent"]]["inputs"][entry["slot"]]
                slot[{"lora_name":"lora","strength_model":"strength","strength_clip":"strengthTwo"}[field]]=x
                slot["on"]=any(values.get(k,0)!=0 for k in ("strength_model","strength_clip"))
            else:
                g[key]["inputs"][field]=x
    for name in ("lora","weight"):
        if name in data["mapping"] and data["mapping"][name][0] in fields:
            del data["mapping"][name]
    if item.mask: raise ValueError("请单独导入重绘工作流")


def install(app,path):
    @app.post("/local-image/connect")
    async def inspect(item:Address):
        try:
            async with asyncio.timeout(10):
                data=await diagnostics.get_json(item.host()+"/object_info/LoraLoader",{})
            options=data["LoraLoader"]["input"]["required"]["lora_name"][0]
            if not isinstance(options,list) or not all(isinstance(s,str) for s in options):
                raise ValueError()
            return dict(loras=options)
        except (httpx.HTTPError,TimeoutError,KeyError,IndexError,TypeError,ValueError):
            raise HTTPException(409,"无法读取 LoRA。请确认 ComfyUI 已启动，并检查局域网地址")

    @app.get("/local-image/{uid}")
    def options(uid:int):
        with connect(path) as db:
            data=read(db,uid)
        graph=data["graph"]
        return dict(controls=controls(graph),kind=data["kind"],builtin=False,
                    mask=graph[data["output"]].get("_meta",{}).get("studio_mask",False))

    @app.post("/local-image")
    def save(item:Setup):
        item.host()
        with story.transaction(path) as db:
            data=read(db,item.workflow)
            configure(data,item)
            address=int(item.ip)
            row=db.execute("SELECT id,name FROM compute_nodes WHERE address=? AND port=?",
                           (address,item.port)).fetchone()
            if row:
                node=row["id"]
            elif db.execute("SELECT 1 FROM compute_nodes WHERE name='ComfyUI'").fetchone():
                node=db.execute("INSERT INTO compute_nodes(name,address,port) VALUES(?,?,?)",
                    (f"ComfyUI {item.ip}:{item.port}",address,item.port)).lastrowid
            else:
                for key,value in (("comfyui_port",item.port),("comfyui_ip",address)):
                    db.execute("""INSERT INTO system_settings(key,value) VALUES(?,?)
                                ON CONFLICT(key) DO UPDATE SET value=excluded.value""",(key,value))
                node=db.execute("SELECT id FROM compute_nodes WHERE name='ComfyUI'").fetchone()[0]
            db.execute("UPDATE compute_nodes SET enabled=1 WHERE id=?",(node,))
            kind=data["kind"]
            graph=toolchain.canonical(data["graph"])
            mapping=toolchain.canonical(data["mapping"])
            name=item.name.strip()+" · "+hashlib.sha256(f"{kind}/{node}/{graph}/{mapping}/{data['output']}".encode()).hexdigest()[:8]
            db.execute("UPDATE workflows SET active=0 WHERE node=? AND kind=?",(node,kind))
            row=db.execute("""INSERT INTO workflows(name,node,kind,graph,mapping,output,active)
                VALUES(?,?,?,?,?,?,1) ON CONFLICT(name) DO UPDATE SET active=1
                WHERE workflows.graph=excluded.graph AND workflows.node=excluded.node
                AND workflows.mapping=excluded.mapping AND workflows.output=excluded.output RETURNING id""",
                (name,node,kind,graph,mapping,data["output"])).fetchone()
            if not row:
                raise ValueError("预设名称冲突")
            if kind=="video":
                db.execute("""INSERT INTO video_workflows(node,graph,mapping,output) VALUES(?,?,?,?)
                    ON CONFLICT(node) DO UPDATE SET graph=excluded.graph,mapping=excluded.mapping,
                    output=excluded.output,revision=revision+1""",(node,graph,mapping,data["output"]))
            for kind in (["image","inpaint"] if item.mask else [kind]):
                db.execute("""INSERT INTO generation_routes(kind,node_id,priority)
                    VALUES(?,?,100) ON CONFLICT(kind,node_id) DO UPDATE SET enabled=1""",(kind,node))
            return dict(id=row[0],node=node)


def masked_png(name,box):
    if not re.fullmatch(asset_names.STEM+r"\.(png|jpe?g|webp)",name):
        raise ValueError("无效原图")
    x,y,r,b=validate_box(box)
    return render_mask(name,x,y,r,b)


def validate_box(box):
    if not box or len(box)!=4:
        raise ValueError("缺少局部重绘坐标")
    x,y,r,b=box
    if not (0<=x<r<=1000 and 0<=y<b<=1000 and 30<=r-x and 30<=b-y and (r-x)*(b-y)<=600000):
        raise ValueError("重绘范围无效，请重新审查并圈出局部区域")
    return box


def render_mask(name,x,y,r,b):
    # Keep RGB intact under transparent pixels. ComfyUI LoadImage inverts alpha.
    vf=("format=rgb24,split[base][m];[m]format=gray,drawbox=color=white:t=fill,"
        f"drawbox=x=iw*{x}/1000:y=ih*{y}/1000:w=iw*{r-x}/1000:h=ih*{b-y}/1000:color=black:t=fill[a];"
        "[base][a]alphamerge,format=rgba")
    return workspace.sandbox(["ffmpeg","-v","error","-protocol_whitelist","file","-i",name,
        "-frames:v","1","-filter_complex_threads","1","-filter_complex",vf,"-c:v","png",
        "-f","image2pipe","-"],capture=True).stdout


class LocalRepair(toolchain.ComfyQueue):
    def __init__(self,path,source,saved=None):
        if saved is not None:
            super().__init__(path,"inpaint",json.loads(saved["graph"]),json.loads(saved["mapping"]),saved["output"])
            return
        raise ValueError("缺少重绘工作流")

    async def submit(self,source,key,inputs):
        import quality, comfy
        p=inputs["inputs"]
        repair=p["repair"]
        box=repair.get("box")
        if not box:
            raise toolchain.NotAccepted("修复模型没有返回蒙版坐标，未提交本地重绘")
        with connect(self.path) as db:
            name=quality.asset(db,p["shot"],p["base"])["file_path"]
        data=await asyncio.to_thread(masked_png,name,box)
        filename=await comfy.upload_image(comfy.node_url(source),hashlib.sha256(data).hexdigest()+".png",data)
        values=dict(p["values"],image=filename,positive=repair["instruction"])
        mapping=self.mapping or dict(seed=("10","seed"),image=("8","image"),positive=("6","text"),negative=("7","text"))
        mapping={k:v for k,v in mapping.items() if k in values}
        graph=renders.build(self.graph,mapping,{k:values[k] for k in mapping})
        job=renders.enqueue(self.path,key,p["shot"],2,graph,self.output,node=source.target,image_kind="inpaint")
        return f"job/{job}"
