"""Fetch a full static ffmpeg (with libx265) into Reelbench's own folder when the system one lacks it.

Nothing is installed system-wide: the build lives in <config>/reelbench/bin and is only used by Reelbench.
Opt out with the REELBENCH_NO_DOWNLOAD=1 environment variable.
"""
import io
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path

URLS = {
    ("linux", "x86_64"): "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz",
    ("linux", "aarch64"): "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-arm64-static.tar.xz",
    ("windows", "amd64"): "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
}
EXE = ".exe" if sys.platform.startswith("win") else ""

status = {"state": "idle", "message": ""}      # idle | working | done | error | unsupported
_lock = threading.Lock()


def bin_dir():
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "reelbench" / "bin"
    return base


def managed(name):
    p = bin_dir() / (name + EXE)
    return str(p) if p.exists() else None


def has_encoder(ffmpeg, enc="libx265"):
    try:
        out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return enc in out


def url_for():
    sysname = "windows" if sys.platform.startswith("win") else sys.platform
    if sysname.startswith("linux"):
        sysname = "linux"
    return URLS.get((sysname, platform.machine().lower()))


def needed():
    """True when we should fetch: no usable ffmpeg+ffprobe, or the system one lacks libx265."""
    if managed("ffmpeg") and managed("ffprobe"):
        return False
    ff = os.environ.get("REELBENCH_FFMPEG") or shutil.which("ffmpeg")
    if os.environ.get("REELBENCH_FFMPEG"):
        return False                         # the user chose their own build
    return not (ff and shutil.which("ffprobe") and has_encoder(ff))


def _extract(data, url, dest):
    dest.mkdir(parents=True, exist_ok=True)
    wanted = {"ffmpeg" + EXE, "ffprobe" + EXE}
    found = set()
    if url.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for n in z.namelist():
                if Path(n).name in wanted and "/bin/" in n.replace("\\", "/"):
                    (dest / Path(n).name).write_bytes(z.read(n)); found.add(Path(n).name)
    else:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as t:
            for m in t.getmembers():
                if m.isfile() and Path(m.name).name in wanted:
                    (dest / Path(m.name).name).write_bytes(t.extractfile(m).read()); found.add(Path(m.name).name)
    for n in found:
        p = dest / n
        p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if found != wanted:
        raise RuntimeError("the download did not contain ffmpeg and ffprobe")


def fetch(url=None, opener=None):
    """Download and unpack. `opener(url) -> bytes` is injectable for tests."""
    url = url or url_for()
    if not url:
        status.update(state="unsupported", message="No automatic ffmpeg download for this system; install ffmpeg-full yourself.")
        return False
    opener = opener or (lambda u: urllib.request.urlopen(
        urllib.request.Request(u, headers={"User-Agent": "Reelbench"}), timeout=60).read())
    with _lock:
        status.update(state="working", message="Downloading ffmpeg (about 80 MB, one time)…")
        try:
            data = opener(url)
            tmp = Path(tempfile.mkdtemp(prefix="rb-ffmpeg-"))
            try:
                _extract(data, url, tmp)
                if not has_encoder(str(tmp / ("ffmpeg" + EXE))):
                    raise RuntimeError("the downloaded ffmpeg has no libx265")
                dest = bin_dir(); dest.mkdir(parents=True, exist_ok=True)
                for n in ("ffmpeg", "ffprobe"):
                    shutil.move(str(tmp / (n + EXE)), str(dest / (n + EXE)))
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        except Exception as e:  # noqa: BLE001
            status.update(state="error", message=f"Could not download ffmpeg: {e}")
            return False
        status.update(state="done", message="Downloaded ffmpeg with H.265 support.")
        return True


def ensure_in_background():
    if os.environ.get("REELBENCH_NO_DOWNLOAD") or not needed():
        return None
    t = threading.Thread(target=fetch, daemon=True)
    t.start()
    return t
