import asset_names
"""Bounded local audition media. Only server-generated names in the pinned workspace."""
import hashlib
import json
import math
import os
import storage
import re
import stat
from uuid import uuid4

import workspace
from db import settings


def safe(name):
    if not re.fullmatch(asset_names.STEM+r"\.(mp4|mkv|webm|wav|flac|mp3|ogg)",name):
        raise ValueError("invalid media name")
    with workspace.directory() as root:
        if not stat.S_ISREG(storage.stat(name,dir_fd=root,follow_symlinks=False).st_mode):
            raise ValueError("regular files only")
    return name


def probe(name,kind):
    data = json.loads(workspace.sandbox(["ffprobe","-v","error","-protocol_whitelist","file",
        "-select_streams",kind+":0","-show_entries","stream=duration,width,height,avg_frame_rate:format=duration",
        "-of","json",safe(name)],capture=True).stdout)
    if not data.get("streams"):
        raise ValueError("missing media stream")
    stream = data["streams"][0]
    duration = float(stream.get("duration") or data["format"]["duration"])
    if not math.isfinite(duration) or duration<=0:
        raise ValueError("invalid duration")
    return dict(stream,ms=math.ceil(duration*1000))


def publish(path,args,ext,required,*,stdin=None):
    if not workspace.status(path,settings(path),required)["ready"]:
        raise OSError("workspace blocked")
    name = uuid4().hex+"."+ext
    tmp = name+".tmp"
    with workspace.directory() as root:
        try:
            workspace.sandbox(["ffmpeg","-nostdin","-n","-loglevel","error","-filter_threads","1",
                "-filter_complex_threads","1",*args,"-threads","1","-f",ext,tmp],
                capture=True,timeout=600,stdin=stdin)
            fd = storage.open(tmp,storage.NOFOLLOW | os.O_RDWR,dir_fd=root)
            with os.fdopen(fd,"rb") as f:
                os.fsync(fd)
                sha = hashlib.file_digest(f,"sha256").hexdigest()
            storage.rename(tmp,name,src_dir_fd=root,dst_dir_fd=root)
            storage.sync(root)
        except Exception:
            try:
                storage.unlink(tmp,dir_fd=root)
            except FileNotFoundError:
                pass
            raise
    return name,sha


def proxy(path,name,fps=2):
    if fps not in (1,2):
        raise ValueError("expected 1 or 2 FPS")
    src = probe(name,"v")
    file,digest = publish(path,["-protocol_whitelist","file","-threads","1","-i",name,
        "-map","0:v:0","-an","-vf",f"fps={fps}:round=up,scale=-2:480,setsar=1",
        "-c:v","libx264","-preset","veryfast","-crf","25","-pix_fmt","yuv420p"],
        "mp4",max(1024**2,src["ms"]*256))
    if probe(file,"v")["height"]!=480:
        raise ValueError("unexpected proxy")
    return {"proxy":file,"sha256":digest,"duration_ms":src["ms"],"fps":fps}


def mix(path,clips,timeline,duration):
    if not clips or len(clips)!=len(timeline):
        raise ValueError("incomplete dialogue")
    args,filters = [],[]
    for i,(clip,line) in enumerate(zip(clips,timeline)):
        args.extend(["-protocol_whitelist","file","-i",safe(clip["filename"])])
        filters.append(f"[{i}:a]aresample=24000,adelay={line['start_ms']}:all=1[c{i}]")
    labels = "".join(f"[c{i}]" for i in range(len(clips)))
    filters.append(f"{labels}amix=inputs={len(clips)}:normalize=0,apad[out]")
    args.extend(["-filter_complex",";".join(filters),"-map","[out]","-t",str(duration/1000),
                 "-c:a","pcm_s16le","-ar","24000","-ac","1"])
    return publish(path,args,"wav",duration*64+4096)
