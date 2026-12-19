"""Bootstrap an isolated environment once, then start a single local worker."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
os.chdir(root)
if sys.version_info < (3, 13):
    sys.exit("Python 3.13+ required")
if sys.prefix == sys.base_prefix:
    sys.exit("Please use start.cmd or start.sh")
if os.name == "nt":
    os.environ["PATH"] = str(root / "bin") + os.pathsep + os.environ["PATH"]
    if not all(shutil.which(exe) for exe in ("ffmpeg.exe", "ffprobe.exe")):
        sys.exit("Install FFmpeg first: winget install -e --id Gyan.FFmpeg.Essentials\n"
                 "Restart your terminal or put ffmpeg.exe and ffprobe.exe in bin/")
else:
    if not all(shutil.which(exe) for exe in ("ffmpeg", "ffprobe", "bwrap")):
        sys.exit("Install ffmpeg and bubblewrap first")
stamp = Path(sys.prefix) / ".studio-requirements"
digest = hashlib.sha256(Path("requirements.txt").read_bytes()).hexdigest()
if not stamp.exists() or stamp.read_text() != digest:
    subprocess.run([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"], check=True)
    stamp.write_text(digest)
sys.path.insert(0, str(root / "app"))
import uvicorn

port = int(os.getenv("STUDIO_PORT", "8765"))
if not 1 <= port <= 65535:
    sys.exit("Invalid STUDIO_PORT")
print(f"Video Studio  http://127.0.0.1:{port}/   Ctrl+C to stop", flush=True)
uvicorn.run("portal:app", host="127.0.0.1", port=port, workers=1)
