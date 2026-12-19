"""Create platform downloads using only tracked runtime files from the Git index."""
from pathlib import Path
import io
import os
import subprocess
import tarfile
import zipfile

os.chdir(Path(__file__).resolve().parents[1])
dist = Path("dist")
dist.mkdir(exist_ok=True)
files = {}
with tarfile.open(fileobj=io.BytesIO(subprocess.check_output(
        ["git", "archive", "--format=tar", subprocess.check_output(
            ["git", "write-tree"], text=True).strip()]))) as repo:
    for item in repo:
        name = item.name
        if not item.isfile():
            continue
        if (name in {"README.md", "LICENSE", "requirements.txt", "SECURITY.md",
                     "example.txt", "scripts/launch.py", "scripts/start.cmd", "scripts/start.sh"}
                or (name.startswith(("web/", "app/", "migrations/"))
                    and name.endswith((".py", ".sql", ".html", ".js", ".css")))):
            data = repo.extractfile(item).read()
            if name == "README.md":
                data = data.replace(b"](CONTRIBUTING.md)", b"](https://github.com/yk-CNMB/video-studio/blob/main/CONTRIBUTING.md)")
                data = data.replace(b"(docs/screenshots/", b"(https://raw.githubusercontent.com/yk-CNMB/video-studio/main/docs/screenshots/").replace(b'src="docs/screenshots/', b'src="https://raw.githubusercontent.com/yk-CNMB/video-studio/main/docs/screenshots/')
            files[name] = data
for platform, script in [("Windows", "start.cmd"), ("Linux", "start.sh")]:
    prefix = "Video-Studio-" + platform
    payload = {prefix + "/" + k: v for k, v in files.items() if not k.startswith("scripts/start.")}
    payload[prefix + "/" + script] = files["scripts/" + script]
    if platform == "Windows":
        with zipfile.ZipFile(dist / (prefix + ".zip"), "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in payload.items():
                z.writestr(name, data)
    else:
        with tarfile.open(dist / (prefix + ".tar.gz"), "w:gz") as tar:
            for name, data in payload.items():
                item = tarfile.TarInfo(name)
                item.size = len(data)
                item.mode = 0o755 if name.endswith(".sh") else 0o644
                tar.addfile(item, io.BytesIO(data))
