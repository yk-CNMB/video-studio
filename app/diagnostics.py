"""Configuration-only checks on load. External reads require an explicit operator request."""
import json,os
from ipaddress import IPv4Address
import httpx
from fastapi import HTTPException


async def get_json(url,headers):
    async with httpx.AsyncClient(trust_env=False,timeout=8) as client:
        async with client.stream("GET",url,headers=headers) as reply:
            reply.raise_for_status()
            raw=bytearray()
            async for chunk in reply.aiter_bytes(65536):
                if len(raw)+len(chunk)>6*1024**2:
                    raise ValueError("返回的模型或节点清单超过 6 MB")
                raw.extend(chunk)
            return json.loads(raw)


def install(app,path,rows):
    async def read(url,headers):
        import asyncio
        try:
            async with asyncio.timeout(10):
                data=await get_json(url,headers)
            if not isinstance(data,dict):
                raise ValueError("预期返回 JSON 对象")
            return data
        except httpx.HTTPStatusError as exc:
            raise HTTPException(409,f"清单接口返回 HTTP {exc.response.status_code}，请核对地址、权限或接口兼容性")
        except (TimeoutError,httpx.HTTPError):
            raise HTTPException(409,"获取清单超时或网络不通")

    @app.post("/inspect/providers/{uid}")
    async def models(uid:int):
        data=rows("SELECT base_url,model_name,api_key_ref FROM api_providers WHERE id=?",uid)
        if not data:
            raise HTTPException(404)
        item=data[0]
        headers={}
        ref=item["api_key_ref"]
        if ref:
            if not ref.startswith("STUDIO_KEY_") or not os.getenv(ref):
                raise HTTPException(409,"请先配置密钥")
            headers["Authorization"]="Bearer "+os.environ[ref]
        result=await read(item["base_url"].rstrip("/")+"/models",headers)
        if not isinstance(result.get("data"),list):
            raise ValueError("该接口不支持标准模型清单")
        ids=[x["id"] for x in result["data"] if isinstance(x,dict) and isinstance(x.get("id"),str)]
        return dict(models=ids[:200],count=len(ids),matched=item["model_name"].split("/",1)[-1] in ids or item["model_name"] in ids)

    @app.post("/inspect/workflows/{uid}")
    async def check(uid:int):
        data=rows("""SELECT w.graph,n.address,n.port FROM workflows w JOIN compute_nodes n
            ON w.node=n.id WHERE w.id=? AND n.enabled=1""",uid)
        if not data:
            raise HTTPException(404,"本地电脑未启用")
        node=data[0]
        url=f'http://{IPv4Address(node["address"])}:{node["port"]}/object_info'
        info=await read(url,{})
        graph=json.loads(node["graph"])
        missing=sorted({n["class_type"] for n in graph.values()}-info.keys())
        return dict(missing=missing,count=len(graph))
