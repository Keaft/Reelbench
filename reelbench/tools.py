"""Finding and running the external programs (ffprobe, mkvmerge, ...)."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

# Environment variable overrides, e.g. REELBENCH_MKVMERGE=/opt/mkvtoolnix/mkvmerge
_ENV = {
    "ffprobe": "REELBENCH_FFPROBE",
    "ffmpeg": "REELBENCH_FFMPEG",
    "mkvmerge": "REELBENCH_MKVMERGE",
    "mkvpropedit": "REELBENCH_MKVPROPEDIT",
    "mkvextract": "REELBENCH_MKVEXTRACT",
    "HandBrakeCLI": "REELBENCH_HANDBRAKECLI",
}

_WINDOWS_DIRS = [
    r"C:\Program Files\MKVToolNix",
    r"C:\Program Files\HandBrake",
    r"C:\Program Files\ffmpeg\bin",
]


class ToolMissing(RuntimeError):
    pass


def find(name):
    env = _ENV.get(name)
    if env and os.environ.get(env):
        return os.environ[env]

    if name in ("ffmpeg", "ffprobe"):          # a downloaded full build beats a system one that lacks x265
        from . import ffget
        m = ffget.managed(name)
        if m:
            return m

    found = shutil.which(name)
    if found:
        return found

    if sys.platform.startswith("win"):
        for d in _WINDOWS_DIRS:
            candidate = Path(d) / f"{name}.exe"
            if candidate.exists():
                return str(candidate)
    return None


def require(name):
    path = find(name)
    if not path:
        hint = {
            "mkvmerge": "Install MKVToolNix (e.g. 'sudo apt install mkvtoolnix').",
            "mkvpropedit": "Install MKVToolNix (e.g. 'sudo apt install mkvtoolnix').",
            "ffprobe": "Install ffmpeg (e.g. 'sudo apt install ffmpeg').",
            "ffmpeg": "Install ffmpeg (e.g. 'sudo apt install ffmpeg').",
            "HandBrakeCLI": "Install HandBrake's command line (e.g. 'sudo apt install handbrake-cli').",
        }.get(name, "")
        env = _ENV.get(name)
        extra = f" Or set {env} to its full path." if env else ""
        raise ToolMissing(f"Could not find '{name}'. {hint}{extra}")
    return path


def run_streaming(cmd, on_line=None, on_err=None, cancel=None):
    """Run a command, calling on_line(line) for each stdout line and
    on_err(line) for stderr lines. `cancel` is an optional threading.Event.
    Returns the exit code."""
    import threading

    proc = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True, bufsize=1,
                            errors="replace")

    def pump(stream, cb):
        for line in stream:
            if cb:
                cb(line.rstrip("\r\n"))

    t_err = threading.Thread(target=pump, args=(proc.stderr, on_err), daemon=True)
    t_err.start()
    for line in proc.stdout:
        if on_line:
            on_line(line.rstrip("\r\n"))
        if cancel is not None and cancel.is_set():
            proc.terminate()
            break
    proc.wait()
    t_err.join(timeout=2)
    if cancel is not None and cancel.is_set():
        raise RuntimeError("Cancelled")
    return proc.returncode


def run(cmd, capture=True, check=True):
    """Run a command. Returns CompletedProcess (text mode)."""
    return subprocess.run(
        [str(c) for c in cmd],
        capture_output=capture,
        stdin=subprocess.DEVNULL,       # ffmpeg otherwise grabs the terminal and leaves it without echo
        text=True,
        check=check,
    )
