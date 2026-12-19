from pathlib import Path
import os

import pytest

import storage
import workspace


def test_worker_lock(tmp_path):
    path = tmp_path / "worker.lock"
    with path.open("a") as first, path.open("a") as second:
        storage.lock(first)
        with pytest.raises(BlockingIOError):
            storage.lock(second)
    with path.open("a") as third:
        storage.lock(third)


def test_binary_download(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "MOUNT", tmp_path)
    with workspace.directory() as root:
        fd = storage.open("part.tmp", os.O_CREAT | os.O_RDWR | storage.NOFOLLOW, dir_fd=root)
        with os.fdopen(fd, "r+b") as output:
            storage.lock(fd)
            output.write(bytes(range(256)))
        storage.rename("part.tmp", "asset.png", src_dir_fd=root, dst_dir_fd=root)
        assert (tmp_path / "asset.png").read_bytes() == bytes(range(256))


@pytest.mark.skipif(os.name != "nt", reason="Windows path validation")
@pytest.mark.parametrize("name", ["../item", "a\\b", "C:item", "NUL.png", "x:stream", "x."])
def test_invalid_path(tmp_path, name):
    with pytest.raises(ValueError):
        storage.open(name, os.O_RDONLY, dir_fd=tmp_path)
