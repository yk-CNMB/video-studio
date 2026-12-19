"""Stream media into the pinned work directory. Never accept a client filesystem path."""
import hashlib
import json
import os
import storage
import subprocess
from uuid import uuid4

import workspace
from db import connect, settings


def probe(fd):
    if os.name == "nt":
        import msvcrt
        from ctypes import WinDLL, create_unicode_buffer, get_last_error, WinError, c_void_p
        buf = create_unicode_buffer(32768)
        size = WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW(
            c_void_p(msvcrt.get_osfhandle(fd)), buf, len(buf), 0)
        if not 0 < size < len(buf):
            raise WinError(get_last_error())
        result = workspace.sandbox(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
            "-show_entries", "stream=codec_type,width,height:format=format_name,duration",
            "-of", "json", buf.value], capture=True)
    else:
        result = subprocess.run([
            "bwrap", "--unshare-all", "--die-with-parent", "--new-session",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--ro-bind", "/etc/alternatives", "/etc/alternatives",
            "--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache",
            "--dev", "/dev", "--tmpfs", "/tmp",
            "--ro-bind", f"/proc/self/fd/{fd}", "/input", "--clearenv", "--",
            "/usr/bin/ffprobe", "-v", "error", "-protocol_whitelist", "file",
            "-show_entries", "stream=codec_type,width,height:format=format_name,duration",
            "-of", "json", "/input"], pass_fds=(fd,), capture_output=True, timeout=30, check=True)
    data = json.loads(result.stdout)
    if not any(s.get("codec_type")=="video" and s.get("width") and s.get("height")
               for s in data["streams"]):
        raise ValueError("no picture")
    fmt = data["format"]
    name = fmt["format_name"].split(",")[0]
    if name in ("png_pipe","jpeg_pipe","webp_pipe"):
        return "image", {"png_pipe":"png","jpeg_pipe":"jpg","webp_pipe":"webp"}[name]
    if name in ("mov","matroska") and float(fmt.get("duration",0)) > 0:
        return "video", "mp4" if name == "mov" else "mkv"
    raise ValueError("unsupported format")


def ingest(path, stream, size, episode, *, shot_no=None, entity=None, purpose="identity", weight=1.0, entry=None, replace=False):
    if (shot_no is None) == (entity is None) or size <= 0:
        raise ValueError("provide exactly one destination and a positive length")
    if not workspace.status(path, settings(path), size)["ready"]:
        raise OSError("workspace blocked")
    uid = uuid4().hex
    tmp = uid + ".tmp"
    with workspace.directory() as root:
        digest = hashlib.sha256()
        fd = storage.open(tmp, os.O_CREAT | os.O_EXCL | os.O_RDWR | storage.NOFOLLOW, 0o600, dir_fd=root)
        owned = tmp
        try:
            with os.fdopen(fd, "w+b") as output:
                left = size
                while left:
                    block = stream.read(min(left, 1024*1024))
                    if not block or len(block)>left:
                        raise ValueError("invalid input length")
                    output.write(block)
                    digest.update(block)
                    left -= len(block)
                if stream.read(1):
                    raise ValueError("excess data")
                output.flush()
                os.fsync(fd)
                output.seek(0)
                if hashlib.file_digest(output,"sha256").digest() != digest.digest():
                    raise OSError("checksum mismatch")
                kind, ext = probe(fd)
            name = uid + "." + ext
            with connect(path) as db:
                if entity is not None:
                    if replace:
                        db.execute("UPDATE entity_references SET active=0 WHERE entity_id=?", (entity,))
                    if kind != "image":
                        raise ValueError("expected image")
                    row = db.execute("""INSERT INTO entity_references(entity_id,filename,sha256,purpose,weight)
                        SELECT b.id,?,?,?,? FROM world_bible b JOIN episodes e ON b.project_id=e.project_id
                        WHERE b.id=? AND e.id=? RETURNING id""",
                        (name,digest.hexdigest(),purpose,weight,entity,episode)).fetchone()
                    if not row:
                        raise ValueError("wrong project")
                else:
                    if entry is not None and entry not in (("2","3") if kind=="image" else ("4","5")):
                        raise ValueError("素材类型与入口不符")
                    state = {"3":"VIDEO_PENDING","5":"COMPOSE_PENDING"}.get(entry,
                        "IMAGE_QC_PENDING" if kind=="image" else "VIDEO_REVIEW_PENDING")
                    row = db.execute("""INSERT INTO shots(episode_id,story_episode,shot_no,input_type,input_source,status)
                        VALUES (?,?,?,?,?,?) RETURNING id""", (episode,episode,shot_no,kind,name,state)).fetchone()
                    db.execute("""INSERT INTO asset_versions(shot_id,asset_type,version_no,file_path,sources_json)
                        VALUES (?,?,1,?,?)""", (row[0],kind,name,json.dumps({"sha256":digest.hexdigest(),"bytes":size})))
                    if entry in ("3","5"):
                        db.execute("UPDATE shots SET entry_stage=? WHERE id=?",(entry,row[0]))
                        db.execute("UPDATE asset_versions SET is_final_selected=1 WHERE shot_id=?",(row[0],))
                        if entry=="3":
                            import video
                            video.plan(db,row[0])
                storage.rename(tmp,name,src_dir_fd=root,dst_dir_fd=root)
                owned = name
                storage.sync(root)
            return row[0]
        except Exception:
            storage.unlink(owned,dir_fd=root)
            raise
