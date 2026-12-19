import asyncio
import time
from uuid import uuid4
import operations
from datetime import timezone
from email.utils import parsedate_to_datetime
from ipaddress import IPv4Address

import httpx

from db import connect, settings

TIMEOUT = 30


async def online(path, timeout=1.0):
    try:
        cfg = await asyncio.to_thread(settings, path)
        host = str(IPv4Address(cfg["comfyui_ip"]))
        async with asyncio.timeout(timeout):
            _, writer = await asyncio.open_connection(host, cfg.get("comfyui_port", 8188))
            writer.close()
            await writer.wait_closed()
        return True
    except (OSError, ValueError, OverflowError, KeyError):
        return False


class ProvidersUnavailable(RuntimeError):
    pass


def candidates(path, stage, capability=None, allow_paid=False):
    with connect(path) as db:
        return [dict(row) for row in db.execute("""
            SELECT * FROM api_providers WHERE stage=? AND enabled=1
            AND cooldown_until<=unixepoch()
            AND (? IS NULL OR EXISTS (SELECT 1 FROM json_each(capabilities) WHERE value=?))
            AND lower(stage) NOT LIKE '%video%'
            ORDER BY priority,id
        """, (stage, capability, capability))]


def cooldown(path, node, retry_after):
    now = int(time.time())
    until = now + max(1, settings(path).get("rate_limit_sleep_sec", 10))
    if retry_after:
        try:
            until = max(until, now + int(retry_after))
        except ValueError:
            try:
                dt = parsedate_to_datetime(retry_after)
                until = max(until, int((dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()))
            except (TypeError, ValueError, OverflowError):
                pass
    with connect(path) as db:
        db.execute("""UPDATE api_providers SET cooldown_until=max(cooldown_until,?)
                      WHERE id=? AND stage=? AND base_url=? AND model_name=? AND provider=?""",
                   (min(until, 2**63-1), node["id"], node["stage"], node["base_url"],
                    node["model_name"], node["provider"]))


async def route(path, stage, invoke, *, capability=None, allow_paid=False, pool=None):
    """Invoke an async adapter. HTTP adapters must return a Response or raise for status."""
    async def available():
        if pool is not None:
            return await asyncio.to_thread(pool)
        return await asyncio.to_thread(candidates, path, stage, capability, allow_paid)
    nodes = await available()
    remaining = {node["id"] for node in nodes}
    while remaining:
        node = next((p for p in nodes if p["id"] in remaining), None)
        if node is None:
            break
        remaining.remove(node["id"])
        request = uuid4().hex
        if not await asyncio.to_thread(operations.reserve, path, node["id"], request):
            continue
        try:
            async with asyncio.timeout(TIMEOUT):
                result = await invoke(node)
                if isinstance(result, httpx.Response):
                    result.raise_for_status()
        except Exception as exc:
            await asyncio.to_thread(operations.record, path, request, uncertain=True)
            response = getattr(exc, "response", None)
            code = getattr(response, "status_code", None) or getattr(exc, "status_code", 0) or 0
            if not (isinstance(exc, (TimeoutError, httpx.TransportError))
                    or code in (408, 429) or 500 <= code < 600):
                raise
            delay = getattr(response, "headers", {}).get("retry-after")
            await asyncio.to_thread(cooldown, path, node, delay)
            if remaining:
                nodes = await available()
        else:
            usage = getattr(result, "usage", None)
            tokens = getattr(usage, "total_tokens", None)
            await asyncio.to_thread(operations.record, path, request, tokens)
            return result
    raise ProvidersUnavailable(stage)


async def chat(path, stage, messages):
    # Load the SDK only for an actual model request.
    import os
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm

    async def invoke(node):
        ref = node["api_key_ref"]
        return await litellm.acompletion(
            model=node["model_name"], api_base=node["base_url"],
            api_key=os.environ[ref] if ref else None, messages=messages,
            timeout=TIMEOUT, num_retries=0,
        )

    return await route(path, stage, invoke)
