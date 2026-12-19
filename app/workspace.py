"""The host broker pins the verified volume; media tools run in a private namespace."""

import os
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path



MOUNT=Path(os.environ.get("STUDIO_MEDIA",Path(__file__).resolve().parents[1]/"media")).resolve()


@contextmanager
def directory(create=False):
    MOUNT.mkdir(mode=0o700,parents=True,exist_ok=True)
    if os.name == "nt":
        yield MOUNT
        return
    fd=os.open(MOUNT,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
    try:
        yield fd
    finally:
        os.close(fd)


def status(path, cfg, required=0):
    sd = shutil.disk_usage(path.parent)
    sd_ok = 100 * sd.used < min(85, cfg.get("sd_card_warn_percent", 85)) * sd.total
    data = {"sd_ok": sd_ok, "ready": False, "state": "unavailable"}
    try:
        with directory() as fd:
            if os.name == "nt":
                total, _, free = shutil.disk_usage(fd)
            else:
                fs = os.fstatvfs(fd)
                free = fs.f_bavail * fs.f_frsize
                total = fs.f_blocks * fs.f_frsize
            if not total:
                return data
            used = 100 * (total - free + required) / total
            safe = (free - required >= max(1,cfg.get("workspace_reserve_gb",2))*1024**3
                    and used < min(85,cfg.get("workspace_stop_percent",85)))
            data.update(free_bytes=free, ready=sd_ok and safe,
                        state="blocked" if not (safe and sd_ok) else
                        "warning" if used >= cfg.get("workspace_warn_percent",75) else "ready")
    except OSError:
        pass
    return data


def sandbox(args, *, capture=False, timeout=30, stdin=None):
    with directory() as fd:
        if os.name == "nt":
            if args[0] not in ("ffmpeg", "ffprobe"):
                raise ValueError("Unexpected media tool")
            exe = shutil.which(args[0]+".exe", path=os.environ["PATH"])
            if not exe:
                raise FileNotFoundError(args[0])
            return subprocess.run([exe, *args[1:]], cwd=fd, check=True, timeout=timeout,
                                  capture_output=capture, input=stdin)
        return subprocess.run([
            "bwrap", "--unshare-all", "--die-with-parent", "--new-session",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--ro-bind", "/etc/alternatives", "/etc/alternatives",
            "--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache",
            "--symlink", "usr/bin", "/bin", "--dev", "/dev", "--proc", "/proc",
            "--tmpfs", "/tmp", "--bind", f"/proc/self/fd/{fd}", "/work",
            "--chdir", "/work", "--clearenv", "--setenv", "PATH", "/usr/bin",
            "--", *args], pass_fds=(fd,), check=True, timeout=timeout, capture_output=capture,input=stdin)
