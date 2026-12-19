"""Shared selection for generation. A ComfyUI graph never goes to an API provider."""
import asyncio
from ipaddress import IPv4Address, IPv4Network
from dataclasses import dataclass
from typing import Protocol

from db import connect


def comfy_endpoint(cfg):
    address = IPv4Address(cfg["comfyui_ip"])
    port = cfg.get("comfyui_port",8188)
    if str(address)=="127.0.0.1" and 1<=port<=65535:
        return f"http://{address}:{port}"
    if not any(address in net for net in NETWORKS) or not 1<=port<=65535:
        raise ValueError("private ComfyUI endpoint required")
    return f"http://{address}:{port}"


NETWORKS = tuple(map(IPv4Network, ("192.168.0.0/16","10.0.0.0/8","172.16.0.0/12")))


@dataclass(frozen=True)
class Source:
    route: int
    family: str
    target: int
    priority: int
    address: int | None
    port: int | None


class Adapter(Protocol):
    async def ready(self, source: Source) -> bool: ...
    async def submit(self, source: Source, task_key: str, inputs: dict) -> str: ...


def configure(path, kind, mode, ordered, *, confirm_video=False):
    """Atomically set the enabled list. Preserve route IDs on reorder."""
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        if kind=='video':
            db.execute("UPDATE generation_routes SET video_consent=0 WHERE kind='video'")
        if not db.execute("UPDATE generation_policy SET mode=? WHERE kind=?", (mode,kind)).rowcount:
            raise ValueError("unknown kind")
        if len(set(ordered)) != len(ordered):
            raise ValueError("duplicate route")
        db.execute("UPDATE generation_routes SET enabled=0 WHERE kind=?", (kind,))
        for rank,(family,target) in enumerate(ordered):
            field = {"local":"node_id","api":"provider_id"}[family]
            db.execute(f"""INSERT INTO generation_routes(kind,{field},priority) VALUES(?,?,?)
                ON CONFLICT(kind,{field}) DO UPDATE SET enabled=1,priority=excluded.priority""",
                (kind,target,rank))
            if kind=='video' and family=='api' and mode!='local_only' and confirm_video:
                db.execute("UPDATE generation_routes SET video_consent=1 WHERE kind='video' AND provider_id=?",(target,))


def candidates(db, kind):
    mode = db.execute("SELECT mode FROM generation_policy WHERE kind=?", (kind,)).fetchone()[0]
    rows = db.execute("""SELECT r.id,r.node_id,r.provider_id,r.priority,n.address,n.port
        FROM generation_routes r LEFT JOIN compute_nodes n ON r.node_id=n.id
        LEFT JOIN api_providers p ON r.provider_id=p.id
        WHERE r.kind=? AND r.enabled=1 AND r.cooldown_until<=unixepoch() AND (
          (n.enabled=1 AND n.cooldown_until<=unixepoch()) OR
          (p.enabled=1 AND p.cooldown_until<=unixepoch()
           AND p.stage=r.kind AND (r.kind!='video' OR r.video_consent=1)
           AND (p.daily_calls IS NULL OR p.daily_calls>(SELECT count(*) FROM api_usage u
                WHERE u.provider_id=p.id AND u.started_at>=unixepoch('now','start of day')))))
        ORDER BY r.priority,r.id""",(kind,))
    result = []
    for rid,node,provider,rank,address,port in rows:
        family = "local" if node is not None else "api"
        if mode.endswith("_only") and mode != family+"_only":
            continue
        result.append(Source(rid,family,node if node is not None else provider,rank,address,port))
    if mode.endswith("_first"):
        result.sort(key=lambda s: mode != s.family+"_first")
    return result


async def choose(path, kind, adapters):
    with connect(path) as db:
        options = candidates(db,kind)
    for source in options:
        adapter = adapters.get((kind,source.family,source.target))
        if adapter is None:
            continue
        try:
            async with asyncio.timeout(3):
                if await adapter.ready(source):
                    return source
        except (OSError,TimeoutError):
            continue
    return None


class Demo:
    """Offline adapter for isolated demonstration jobs, no network or disk output."""
    def __init__(self, available=True):
        self.available = available

    async def ready(self, source):
        return self.available

    async def submit(self, source, task_key, inputs):
        return f"demo/{source.family}/{source.target}/{task_key}"


async def simulate(path,kind,key,available):
    adapters = {(kind,*target):Demo(up) for target,up in available.items()}
    source = await choose(path,kind,adapters)
    result = "waiting"
    if source:
        result = await adapters[kind,source.family,source.target].submit(source,key,{})
    with connect(path) as db:
        db.execute("INSERT INTO generation_history(task_key,kind,source,outcome) VALUES(?,?,?,?)",
                   (key,kind,"demo",result))
    return result
