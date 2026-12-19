"""Resume only for the same strong ETag. Keep partial bytes on the verified disk."""
import storage
import hashlib
import json
import os
import re

import intake
import renders
import workspace
from db import settings


def publish(root, tmp, name):
    # Never replace an unrelated file. Only the single render worker publishes.
    try:
        storage.stat(name,dir_fd=root,follow_symlinks=False)
    except FileNotFoundError:
        storage.rename(tmp,name,src_dir_fd=root,dst_dir_fd=root)
        storage.sync(root)
        return
    raise FileExistsError(name)


def recover_file(root, key, kind, total):
    try:
        fd = storage.open(key+".receipt",os.O_RDONLY|storage.NOFOLLOW,dir_fd=root)
    except FileNotFoundError:
        return None
    with os.fdopen(fd,"rb") as receipt:
        meta = json.loads(receipt.read(512))
    if meta["ext"] not in ("png","jpg","webp","mp4","mkv"):
        raise ValueError("invalid receipt")
    name = key+"."+meta["ext"]
    try:
        fd = storage.open(name,os.O_RDONLY|storage.NOFOLLOW,dir_fd=root)
    except FileNotFoundError:
        return None
    with os.fdopen(fd,"rb") as data:
        if os.fstat(fd).st_size != total:
            raise OSError("length mismatch")
        ext,sha = check_file(data,kind,meta["sha"])
        if ext != meta["ext"]:
            raise OSError("type mismatch")
        return name,sha


def plan(status, headers, offset, total, tag):
    if headers.get("Content-Encoding","identity") != "identity":
        raise ValueError("unexpected encoding")
    if tag and headers.get("ETag") != tag:
        raise ValueError("source changed")
    if status == 200 and int(headers.get("Content-Length",-1)) == total:
        return 0,total
    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)",headers.get("Content-Range",""))
    if status == 206 and match and tag:
        start,end,length = map(int,match.groups())
        if start == offset and start <= end < length == total:
            return start,end+1
    raise ValueError("invalid download range")


def check_file(handle, kind, expected):
    handle.flush()
    if handle.writable():
        os.fsync(handle.fileno())
    handle.seek(0)
    digest = hashlib.file_digest(handle,"sha256").hexdigest()
    if digest != expected:
        raise OSError("readback mismatch")
    actual,ext = intake.probe(handle.fileno())
    if actual != kind:
        raise ValueError("unexpected media type")
    return ext,digest


async def download(session, path, item, params, *, url=None, auth=None):
    url = url or item["endpoint"]+"/view"
    opts = dict(params=params,allow_redirects=False)
    base = {"Accept-Encoding":"identity",**(auth or {})}
    async with session.get(url, headers={**base,"Range":"bytes=0-0"}, **opts) as response:
        tag = response.headers.get("ETag","")
        if not tag.startswith('"') or not tag.endswith('"'):
            tag = ""
        if response.status == 206:
            total = int(response.headers["Content-Range"].split("/")[-1])
        elif response.status == 200:
            total = int(response.headers["Content-Length"])
        else:
            raise OSError("output unavailable")
    if total < 1:
        raise ValueError("empty output")
    key = hashlib.sha256(repr((item["request_key"],sorted(params.items()),tag,total)).encode()).hexdigest()
    tmp = key+".tmp"
    cfg = settings(path)
    if not workspace.status(path,cfg)["ready"]:
        raise OSError("workspace blocked")
    with workspace.directory() as root:
        kind = "image" if item["stage"]==2 else "video"
        found = recover_file(root,key,kind,total)
        if found:
            return renders.complete(path,item,*found,total,publish_file=True)
        fd = storage.open(tmp,os.O_CREAT|os.O_RDWR|storage.NOFOLLOW,0o600,dir_fd=root)
        with os.fdopen(fd,"r+b") as output:
            storage.lock(fd)
            offset = output.seek(0,2)
            if not tag or offset > total:
                output.truncate(0)
                offset = 0
            output.seek(0)
            digest = hashlib.file_digest(output,"sha256")
            output.seek(offset)
            while offset < total:
                if not workspace.status(path,cfg,total-offset)["ready"]:
                    raise OSError("workspace blocked")
                headers = base.copy()
                if tag:
                    headers.update({"Range":f"bytes={offset}-{min(total,offset+8388608)-1}", "If-Range":tag})
                async with session.get(url,headers=headers,**opts) as response:
                    start,stop = plan(response.status,response.headers,offset,total,tag)
                    if start != offset:
                        if not workspace.status(path,cfg,total)["ready"]:
                            raise OSError("not enough space to restart")
                        output.seek(0)
                        output.truncate(0)
                        offset = 0
                        digest = hashlib.sha256()
                    async for block in response.content.iter_chunked(262144):
                        if offset+len(block)>stop:
                            raise ValueError("excess data")
                        output.write(block)
                        digest.update(block)
                        offset += len(block)
                    output.flush()
                    os.fsync(fd)
                    if offset != stop:
                        raise OSError("short transfer")
            ext,sha = check_file(output,kind,digest.hexdigest())
            name = key+"."+ext
            receipt = key+".receipt.tmp"
            note = storage.open(receipt,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|storage.NOFOLLOW,0o600,dir_fd=root)
            with os.fdopen(note,"w") as f:
                json.dump({"ext":ext,"sha":sha},f)
                f.flush()
                os.fsync(note)
            storage.replace(receipt,key+".receipt",src_dir_fd=root,dst_dir_fd=root)
            storage.sync(root)
            if os.name == 'nt':
                output.close()  # NTFS requires the source handle closed before rename.
            publish(root,tmp,name)
            return renders.complete(path,item,name,sha,total,publish_file=True)
