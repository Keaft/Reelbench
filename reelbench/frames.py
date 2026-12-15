"""Pictures and short preview clips for the web UI's scrubber.

Browsers can't play most rips (MPEG-2, HEVC, AC-3 in MKV), so the server
decodes with ffmpeg:
  * frame(): the exact frame at a timestamp (used while scrubbing / stepping)
  * thumb(): a fast, approximate picture (filmstrip)
  * frame_times(): real frame timestamps near a point (for frame-by-frame steps)
  * clip(): a few seconds as browser-friendly MP4 with sound
"""

import hashlib
import json
import os
import threading
from pathlib import Path

from . import tools

# Blu-ray remuxes are big and slow to decode: never run more than a few preview jobs at once,
# or a flurry of scrubbing requests drags every one of them out.
_thumb_slots = threading.BoundedSemaphore(3)
_frame_slots = threading.BoundedSemaphore(2)
_clip_slots = threading.BoundedSemaphore(1)
_NOEXTRA = ["-an", "-sn", "-dn"]          # don't open audio/subtitle/data streams for a picture

_info_cache = {}
_locks = {}
_locks_guard = threading.Lock()


def cache_dir():
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "reelbench"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _key(path, *parts):
    st = Path(path).stat()
    raw = json.dumps([str(path), st.st_mtime, st.st_size, *parts])
    return hashlib.sha1(raw.encode()).hexdigest()


def _lock_for(key):
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def video_info(path):
    """{'start': first video pts, 'fps': float, 'interlaced': bool, 'width', 'height'}"""
    k = _key(path, "info")
    if k in _info_cache:
        return _info_cache[k]
    r = tools.run([tools.require("ffprobe"), "-v", "error", "-select_streams", "v:0",
                   "-show_entries", "stream=start_time,avg_frame_rate,r_frame_rate,field_order,width,height",
                   "-of", "json", str(path)])
    s = (json.loads(r.stdout).get("streams") or [{}])[0]

    def rate(x):
        try:
            a, b = (x or "0/1").split("/")
            return float(a) / float(b) if float(b) else 0.0
        except ValueError:
            return 0.0

    info = {
        "start": float(s.get("start_time") or 0),
        "fps": rate(s.get("avg_frame_rate")) or rate(s.get("r_frame_rate")) or 25.0,
        "interlaced": s.get("field_order") not in (None, "progressive", "unknown"),
        "width": s.get("width") or 0, "height": s.get("height") or 0,
    }
    _info_cache[k] = info
    return info


def _deint(path):
    return "bwdif=mode=send_frame:deint=interlaced," if video_info(path)["interlaced"] else ""


def frame(path, t, width=960):
    """JPEG of the first frame with timestamp >= t (frame-exact)."""
    k = _key(path, "frame", round(t, 4), width)
    out = cache_dir() / "frames" / f"{k}.jpg"
    if out.exists():
        return out.read_bytes()
    out.parent.mkdir(exist_ok=True)
    with _lock_for(k):
        if not out.exists():
            seek = max(0.0, t - 3.0)
            vf = f"{_deint(path)}select='gte(t\\,{t - 0.0005:.6f})',scale={width}:-2"
            ff = tools.require("ffmpeg")
            with _frame_slots:
                tools.run([ff, "-v", "error", "-y", "-copyts", "-ss", f"{seek:.3f}",
                           "-i", str(path), *_NOEXTRA, "-map", "0:v:0", "-vf", vf, "-frames:v", "1",
                           "-q:v", "3", str(out)], check=False)
                if not out.exists():
                    # t is at or past the last frame: show the last frame instead
                    tools.run([ff, "-v", "error", "-y", "-sseof", "-3",
                               "-i", str(path), *_NOEXTRA, "-map", "0:v:0",
                               "-vf", f"{_deint(path)}scale={width}:-2",
                               "-update", "1", "-q:v", "3", str(out)])
    return out.read_bytes()


def thumb(path, t, width=192):
    """Fast approximate picture near t (nearest keyframe)."""
    k = _key(path, "thumb", round(t, 1), width)
    out = cache_dir() / "thumbs" / f"{k}.jpg"
    if out.exists():
        return out.read_bytes()
    out.parent.mkdir(exist_ok=True)
    with _lock_for(k):
        if not out.exists():
            with _thumb_slots:
                if not out.exists():
                    tools.run([tools.require("ffmpeg"), "-v", "error", "-y", "-ss", f"{max(0, t):.3f}",
                               "-noaccurate_seek", "-i", str(path), *_NOEXTRA, "-map", "0:v:0",
                               "-vf", f"scale={width}:-2", "-frames:v", "1", "-q:v", "5", str(out)])
    return out.read_bytes()


def frame_times(path, t, before=2.0, after=2.0):
    """Sorted real frame timestamps in [t-before, t+after]."""
    start = max(0.0, t - before)
    r = tools.run([tools.require("ffprobe"), "-v", "error", "-select_streams", "v:0",
                   "-read_intervals", f"{start:.3f}%+{before + after:.3f}",
                   "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)])
    times = set()
    for line in r.stdout.split():
        try:
            times.add(round(float(line.strip(",")), 6))
        except ValueError:
            pass
    return sorted(x for x in times if start - 0.001 <= x <= t + after + 0.001)


def _audio_list(audio):
    """'0', '0,2', 'none' or an int -> list of audio stream ordinals ([] = silent)."""
    if isinstance(audio, int):
        return [audio]
    a = str(audio or "").strip().lower()
    if a in ("", "none"):
        return []
    return sorted({int(x) for x in a.split(",") if x.strip().isdigit()})


def clip(path, t, duration=8.0, audio_index=0):
    """Path of a cached browser-playable MP4 (H.264 + AAC stereo) starting at t.
    `audio_index` may be one audio track number, several ('0,2': mixed together) or 'none'."""
    ords = _audio_list(audio_index)
    k = _key(path, "clip", round(t, 2), duration, ords)
    out = cache_dir() / "clips" / f"{k}.mp4"
    if out.exists():
        return out
    out.parent.mkdir(exist_ok=True)
    with _lock_for(k):
        if not out.exists():
            tmp = out.with_suffix(".part.mp4")
            vi = video_info(path)
            rel = max(0.0, t - vi["start"])
            deint = "yadif=mode=send_frame," if video_info(path)["interlaced"] else ""   # cheaper than bwdif
            if not ords:
                aargs = ["-an"]
            elif len(ords) == 1:
                aargs = ["-map", f"0:a:{ords[0]}?", "-c:a", "aac", "-ac", "2", "-b:a", "96k"]
            else:                      # several tracks heard together, each folded down to stereo first
                legs = "".join(f"[0:a:{o}]aformat=channel_layouts=stereo[a{n}];" for n, o in enumerate(ords))
                mix = "".join(f"[a{n}]" for n in range(len(ords)))
                aargs = ["-filter_complex", f"{legs}{mix}amix=inputs={len(ords)}:normalize=0,alimiter[am]",
                         "-map", "[am]", "-c:a", "aac", "-b:a", "96k"]
            with _clip_slots:
                tools.run([tools.require("ffmpeg"), "-v", "error", "-y", "-ss", f"{rel:.3f}",
                           "-i", str(path), "-t", f"{duration:.2f}", "-sn", "-dn",
                           "-map", "0:v:0", *aargs,
                           "-vf", f"{deint}scale=-2:'min(432,ih)'",
                           "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
                           "-movflags", "+faststart", str(tmp)])
            tmp.replace(out)
    return out
