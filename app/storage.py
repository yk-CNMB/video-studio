"""Relative media operations and non-blocking locks. Windows requires a private NTFS directory."""
import os

if os.name != "nt":
    import fcntl
    from os import open, stat, unlink, rename, replace, link, fsync as sync
    from os import O_NOFOLLOW as NOFOLLOW, O_NONBLOCK as NONBLOCK

    def lock(file):
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
else:
    import msvcrt
    import stat as flags
    from pathlib import PureWindowsPath

    NOFOLLOW = NONBLOCK = 0

    def lock(file):
        fd = file if isinstance(file, int) else file.fileno()
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        try:
            # Lock beyond the data so ffprobe can read an in-progress download.
            os.lseek(fd, 1 << 50, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except PermissionError as exc:
            raise BlockingIOError("Worker busy") from exc
        finally:
            os.lseek(fd, pos, os.SEEK_SET)

    def _path(root, name):
        if (not name or name in (".", "..") or PureWindowsPath(name).name != name
                or os.path.isreserved(name) or name.endswith((" ", "."))):
            raise ValueError("Invalid media filename")
        path = root / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            return path
        if info.st_file_attributes & flags.FILE_ATTRIBUTE_REPARSE_POINT or not flags.S_ISREG(info.st_mode):
            raise ValueError("Regular files only")
        return path

    def open(name, flags, mode=0o600, *, dir_fd):
        return os.open(_path(dir_fd, name), flags | os.O_BINARY, mode)

    def stat(name, *, dir_fd, follow_symlinks=False):
        return _path(dir_fd, name).lstat()

    def unlink(name, *, dir_fd):
        _path(dir_fd, name).unlink()

    def _pair(operation):
        def apply(src, dst, *, src_dir_fd, dst_dir_fd, follow_symlinks=False):
            operation(_path(src_dir_fd, src), _path(dst_dir_fd, dst))
        return apply

    rename = _pair(os.rename)
    replace = _pair(os.replace)
    link = _pair(os.link)

    def sync(root):
        # Windows has no os.fsync equivalent for a directory handle.
        pass
