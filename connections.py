"""One form for compatible endpoints. Probes never persist credentials."""
import asyncio
import re
import os
import secrets

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, HttpUrl, SecretStr

import diagnostics, maintenance, story, api_presets
from db import connect


class Endpoint(BaseModel):
    uid: int | None = None
    base_url: HttpUrl
    key: SecretStr = SecretStr("")
    clear: bool = False

    def url(self):
        u=self.base_url
        if u.username or u.password or u.query or u.fragment:
            raise HTTPException(422,"请填写不含密钥和查询参数的服务地址")
        url=str(u).rstrip("/")
        for suffix in ("/chat/completions","/models","/images/generations","/audio/speech"):
            if url.endswith(suffix):
                return url[:-len(suffix)]
        return url

    def resolve(self,db):
        old=None
        if self.uid is not None:
            old=db.execute("SELECT * FROM api_providers WHERE id=?",(self.uid,)).fetchone()
            if not old:
                raise HTTPException(404,"该接口已删除")
        value=self.key.get_secret_value().strip()
        if value and (self.clear or not value.isascii() or not value.isprintable()):
            raise HTTPException(422,"请检查密钥或取消清除密钥")
        ref=old["api_key_ref"] if old else None
        if ref and not value and not self.clear:
            if old["base_url"].rstrip("/")!=self.url():
                raise HTTPException(409,"更换地址后请重新填入密钥，或勾选清除旧密钥")
            if not ref.startswith("STUDIO_KEY_") or not os.getenv(ref):
                raise HTTPException(409,"找不到原密钥，请重新填写")
            return ref,os.environ[ref]
        return None,value


class Connection(Endpoint):
    stage: str
    copy_uid: int | None = None
    name: str | None = Field(default=None,max_length=90)
    model_name: str = Field(min_length=1,max_length=512)
    enabled: bool = False
    native: bool = False


def install(app,path):
    api_presets.install(app,path)

    @app.post("/connections/models")
    async def probe(item:Endpoint):
        url=item.url()
        with connect(path) as db:
            _,key=item.resolve(db)
        try:
            async with asyncio.timeout(10):
                data=await diagnostics.get_json(url+"/models",{"Authorization":"Bearer "+key} if key else {})
        except httpx.HTTPStatusError as exc:
            code=exc.response.status_code
            reason="请检查密钥和访问权限" if code in (401,403) else "请检查地址，或直接填写模型名"
            raise HTTPException(409,f"模型列表返回 HTTP {code}，{reason}") from None
        except (ValueError,httpx.HTTPError,TimeoutError):
            raise HTTPException(409,"无法读取模型，请检查地址和网络。也可以手动填写模型名") from None
        rows=data.get("data") if isinstance(data,dict) else data
        ids=list(dict.fromkeys(r["id"] for r in rows if isinstance(r,dict)
                 and isinstance(r.get("id"),str) and r["id"].strip())) if isinstance(rows,list) else []
        if not ids:
            raise HTTPException(409,"没有返回可选模型，请手动填写模型名")
        return {"models":ids}

    @app.post("/connections")
    def save(item:Connection):
        url=item.url()
        host=item.base_url.host
        label={"api.openai.com":"OpenAI","api.deepseek.com":"DeepSeek","openrouter.ai":"OpenRouter"}.get(host,host)
        user_name=(item.name or "").strip()
        label=user_name or label
        model=item.model_name.strip()
        plain=model
        if not model:
            raise HTTPException(422,"请选择或输入模型")
        if item.stage in ("storyboard","prompt","feedback_agent") and not item.native:
            model="openai/"+model
        created=None
        try:
            with story.transaction(path) as db:
                api_presets.adopt(db)
                old=db.execute("SELECT api_key_ref,preset_id,stage FROM api_providers WHERE id=?",(item.uid,)).fetchone()
                if old and api_presets.busy(db,old["preset_id"]):
                    raise HTTPException(409,"正在用此预设生成视频，请完成后再编辑")
                refs=set()
                if item.copy_uid and item.uid:
                    raise HTTPException(422,"复制时请创建独立预设")
                ref,value=(item.model_copy(update={"uid":item.copy_uid}) if item.copy_uid else item).resolve(db)
                if value and not ref:
                    ref="STUDIO_KEY_WEB_"+str(secrets.randbits(96))
                    target=maintenance.private(path)/ref
                    fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                    created=target
                    with os.fdopen(fd,"w",encoding="utf8") as out:
                        out.write(value)
                        out.flush()
                        os.fsync(out.fileno())
                    os.environ[ref]=value
                if item.uid is None:
                    uid=db.execute("""INSERT INTO api_providers
                         (provider,model_name,base_url,api_key_ref,enabled,stage)
                         VALUES(?,?,?,?,?,?)""",(label,model,url,ref,item.enabled,item.stage)).lastrowid
                    if user_name:
                        pid=db.execute("INSERT INTO api_presets(name,model,native) VALUES(?,?,?)",
                            (user_name,plain,item.native)).lastrowid
                        db.execute("UPDATE api_providers SET preset_id=? WHERE id=?",(pid,uid))
                    else:
                        api_presets.adopt(db)
                        pid=db.execute("SELECT preset_id FROM api_providers WHERE id=?",(uid,)).fetchone()[0]
                else:
                    uid=item.uid
                    if not old or old["stage"]!=item.stage:
                        raise HTTPException(409,"接口环节不匹配")
                    pid=old["preset_id"]
                    db.execute("UPDATE api_presets SET name=coalesce(?,name),model=?,native=? WHERE id=?",
                               (user_name or None,plain,item.native,pid))
                    for bound in db.execute("SELECT * FROM api_providers WHERE preset_id=?",(pid,)).fetchall():
                        refs.add(bound["api_key_ref"])
                        db.execute("""UPDATE api_providers SET provider=?,model_name=?,base_url=?,api_key_ref=?,
                           enabled=? WHERE id=?""",(label,
                           api_presets.model_for(bound["stage"],plain,item.native),url,ref,
                           item.enabled,bound["id"]))
                if item.stage in api_presets.STAGES and item.uid is None and (user_name or item.enabled):
                    api_presets.attach(db,pid,item.stage)
        except BaseException:
            if created:
                os.environ.pop(created.name,None)
                created.unlink(missing_ok=True)
            raise
        for previous in refs-{ref}:
            release(path,previous)
        return dict(id=uid,provider=label,preset_id=pid)


def release(path,ref):
    if re.fullmatch("STUDIO_KEY_WEB_[0-9]+",ref or ""):
        with connect(path) as db:
            if not db.execute("SELECT 1 FROM api_providers WHERE api_key_ref=?",(ref,)).fetchone():
                (maintenance.private(path)/ref).unlink(missing_ok=True)
                os.environ.pop(ref,None)
