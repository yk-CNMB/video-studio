import os
import shutil
import sqlite3
from contextlib import asynccontextmanager
from ipaddress import IPv4Address
from typing import Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import model_validator, BaseModel, ConfigDict, Field, HttpUrl, StrictInt

from db import ROOT, connect, initialize, settings
import jobs
import workspace
from routing import online


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Provider(Body):
    capabilities: list[str] = Field(default_factory=list)
    @model_validator(mode="before")
    @classmethod
    def legacy(cls,data):
        if isinstance(data,dict):
            return {k:v for k,v in data.items() if k!="cost_class"}
        return data

    stage: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    model_name: str = Field(min_length=1)
    base_url: HttpUrl
    api_key_ref: str | None = Field(None, pattern=r"^STUDIO_KEY_[A-Z0-9_]+$")
    priority: int = Field(100, ge=0, le=2147483647)
    enabled: bool = True


class Setting(Body):
    value: StrictInt | IPv4Address


class NewSetting(Setting):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")


class Shot(Body):
    episode_id: str = Field(min_length=1)
    shot_no: int = Field(ge=0, le=2147483647)
    input_type: Literal["text", "image", "video"]
    input_source: str = Field(min_length=1)
    priority: int = Field(100, ge=0, le=2147483647)


def encode(key, value):
    limits = {"auto_start_video": (0,1), "workspace_warn_percent": (1,85),
              "workspace_stop_percent": (1,85), "workspace_reserve_gb": (20, 100000),
              "sd_card_warn_percent": (1,85)}
    if key in limits:
        low, high = limits[key]
        if type(value) is not int or not low <= value <= high:
            raise HTTPException(422, "Unsafe setting")
    if key == "comfyui_ip":
        ip = IPv4Address(value) if isinstance(value, IPv4Address) else None
        if ip and ip.version == 4:
            return int(ip)
    elif type(value) is int and -(2**63) <= value < 2**63:
        if key != "comfyui_port" or 1 <= value <= 65535:
            if key == "allow_cloud_video_fallback" and value != 0:
                raise HTTPException(403, "Cloud video disabled in milestone 1")
            return value
    raise HTTPException(422, "Invalid setting value")


def create_app(path=ROOT / "studio.db", media=ROOT / "media"):
    @asynccontextmanager
    async def lifespan(app):
        initialize(path)
        media.mkdir(exist_ok=True)
        yield

    app = FastAPI(title="Video Studio", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=os.getenv("STUDIO_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(","),
        allow_methods=["GET", "HEAD", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", "Range"],
        expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
    )
    app.mount("/media", StaticFiles(directory=media, check_dir=False), name="media")

    def query(sql, params=(), many=False):
        try:
            with connect(path) as db:
                rows = [dict(row) for row in db.execute(sql, params)]
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409 if "UNIQUE" in str(exc) else 422, "Constraint violation") from exc
        if many:
            return rows
        if not rows:
            raise HTTPException(404, "Not found")
        return rows[0]

    @app.get("/health")
    async def health():
        usage = shutil.disk_usage(path.parent)
        return {"status": "ok", "gpu_online": await online(path),
                "sd_free_percent": round(100 * usage.free / usage.total, 2)}

    @app.get("/api_providers")
    def providers():
        return query("SELECT * FROM api_providers ORDER BY priority,id", many=True)

    @app.get("/api_providers/{id}")
    def provider(id: int):
        return query("SELECT * FROM api_providers WHERE id=?", (id,))

    def fields(p):
        if p.base_url.username or p.base_url.password or p.base_url.query or p.base_url.fragment:
            raise HTTPException(422, "Use a clean base URL and api_key_ref")
        import json
        return (p.stage, p.provider, p.model_name, str(p.base_url), p.api_key_ref, p.priority,
                p.enabled, json.dumps(p.capabilities))

    @app.post("/api_providers", status_code=201)
    def add_provider(p: Provider):
        return query("""INSERT INTO api_providers
            (stage,provider,model_name,base_url,api_key_ref,priority,enabled,capabilities)
            VALUES (?,?,?,?,?,?,?,?) RETURNING *""", fields(p))

    @app.put("/api_providers/{id}")
    def update_provider(id: int, p: Provider):
        return query("""UPDATE api_providers SET stage=?,provider=?,model_name=?,base_url=?,
            api_key_ref=?,priority=?,enabled=?,capabilities=? WHERE id=? RETURNING *""", (*fields(p), id))

    @app.delete("/api_providers/{id}")
    def delete_provider(id: int):
        import connections
        removed=query("DELETE FROM api_providers WHERE id=? RETURNING api_key_ref", (id,))
        connections.release(path,removed["api_key_ref"])
        return Response(status_code=204)

    def decode(row):
        if row["key"] == "comfyui_ip":
            row["value"] = str(IPv4Address(row["value"]))
        return row

    @app.get("/system_settings")
    def list_settings():
        return [decode(row) for row in query("SELECT * FROM system_settings ORDER BY key", many=True)]

    @app.get("/system_settings/{key}")
    def setting(key: str):
        return decode(query("SELECT * FROM system_settings WHERE key=?", (key,)))

    @app.post("/system_settings", status_code=201)
    def add_setting(item: NewSetting):
        return decode(query("INSERT INTO system_settings(key,value) VALUES (?,?) RETURNING *",
                            (item.key, encode(item.key, item.value))))

    @app.put("/system_settings/{key}")
    def update_setting(key: str, item: Setting):
        return decode(query("UPDATE system_settings SET value=? WHERE key=? RETURNING *",
                            (encode(key, item.value), key)))

    @app.delete("/system_settings/{key}")
    def delete_setting(key: str):
        query("DELETE FROM system_settings WHERE key=? RETURNING key", (key,))
        return Response(status_code=204)

    @app.post("/shots", status_code=201)
    def inject(shot: Shot):
        state = {"text": "STORYBOARD_PENDING", "image": "IMAGE_QC_PENDING",
                 "video": "VIDEO_REVIEW_PENDING"}[shot.input_type]
        return query("""INSERT INTO shots(episode_id,shot_no,input_type,input_source,status,priority)
            VALUES (?,?,?,?,?,?) RETURNING id,episode_id,shot_no,input_type,status,priority""",
                     (shot.episode_id, shot.shot_no, shot.input_type, shot.input_source, state, shot.priority))

    @app.get("/api/v1/workspace")
    def drive():
        return workspace.status(path, settings(path))

    @app.get("/api/v1/jobs")
    def queue():
        return query("SELECT id,stage,state,priority,manual,retries,next_at FROM jobs ORDER BY id DESC LIMIT 100", many=True)

    @app.post("/api/v1/jobs/simulate")
    def simulate(key: str, stage: Literal["1","2","3","4","5"], priority: int = 100):
        try:
            return {"id": jobs.enqueue(path, key, int(stage), priority)}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/v1/jobs/start-video-batch")
    def start_video():
        return {"released": jobs.start_batch(path)}

    @app.post("/api/v1/jobs/{jid}/{command}")
    def change(jid: int, command: Literal["pause","resume","retry","cancel"]):
        try:
            jobs.action(path, jid, command)
        except (KeyError, ValueError) as exc:
            raise HTTPException(409, "Missing job or unsafe transition") from exc
        return {"id": jid}

    return app


app = create_app()
