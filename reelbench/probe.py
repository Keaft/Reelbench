"""Reading information out of media files (duration, chapters, tracks, keyframes)."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import tools
from .timeline import Chapter


@dataclass
class Track:
    id: int                 # mkvmerge track ID
    type: str               # 'video' | 'audio' | 'subtitles'
    codec: str
    language: str = "und"
    name: str = ""
    channels: int = 0
    default: bool = False
    forced: bool = False
    codec_id: str = ""
    width: int = 0
    height: int = 0
    display_width: int = 0   # how wide the picture is meant to be shown
    display_height: int = 0

    def describe(self):
        bits = [f"#{self.id}", self.type, self.codec, self.language]
        if self.channels:
            bits.append(f"{self.channels}ch")
        if self.name:
            bits.append(f'"{self.name}"')
        if self.forced:
            bits.append("forced")
        return " ".join(bits)

    def signature(self):
        """What has to match between discs for mkvmerge to append them."""
        return (self.type, self.codec.lower())


@dataclass
class MediaInfo:
    path: Path
    duration: float
    chapters: list = field(default_factory=list)
    tracks: list = field(default_factory=list)
    track_id_source: str = "mkvmerge"


def _ffprobe_json(path, *args):
    cmd = [tools.require("ffprobe"), "-v", "error", "-of", "json", *args, str(path)]
    return json.loads(tools.run(cmd).stdout or "{}")


def duration(path):
    data = _ffprobe_json(path, "-show_entries", "format=duration")
    return float(data["format"]["duration"])


def chapters(path):
    data = _ffprobe_json(path, "-show_chapters")
    out = []
    for c in data.get("chapters", []):
        title = (c.get("tags") or {}).get("title", "")
        out.append(Chapter(float(c["start_time"]), title))
    return out


def _tracks_mkvmerge(path):
    exe = tools.find("mkvmerge")
    if not exe:
        return None
    data = json.loads(tools.run([exe, "-J", str(path)]).stdout)
    out = []
    for t in data.get("tracks", []):
        p = t.get("properties", {})
        out.append(Track(
            id=t["id"],
            type=t["type"],
            codec=t.get("codec", ""),
            language=p.get("language", "und"),
            name=p.get("track_name", ""),
            channels=p.get("audio_channels", 0) or 0,
            default=bool(p.get("default_track")),
            forced=bool(p.get("forced_track")),
            codec_id=p.get("codec_id", ""),
            width=int((p.get("pixel_dimensions") or "0x0").split("x")[0]),
            height=int((p.get("pixel_dimensions") or "0x0").split("x")[1]),
            display_width=int((p.get("display_dimensions") or "0x0").split("x")[0]),
            display_height=int((p.get("display_dimensions") or "0x0").split("x")[1]),
        ))
    return out


def _display_from_ffprobe(s):
    """display size from ffprobe's display_aspect_ratio ('16:9'), keeping the height."""
    h = s.get("height") or 0
    try:
        a, b = (s.get("display_aspect_ratio") or "0:1").split(":")
        if h and float(b) and float(a):
            return {"display_width": int(round(h * float(a) / float(b))), "display_height": h}
    except ValueError:
        pass
    return {}


def _tracks_ffprobe(path):
    data = _ffprobe_json(path, "-show_streams")
    kind = {"video": "video", "audio": "audio", "subtitle": "subtitles"}
    out = []
    for s in data.get("streams", []):
        t = kind.get(s.get("codec_type"))
        if not t:
            continue  # attachments, data streams
        tags = s.get("tags") or {}
        disp = s.get("disposition") or {}
        out.append(Track(
            id=s["index"],
            type=t,
            codec=s.get("codec_name", ""),
            language=tags.get("language", "und"),
            name=tags.get("title", ""),
            channels=s.get("channels", 0) or 0,
            default=bool(disp.get("default")),
            forced=bool(disp.get("forced")),
            width=s.get("width", 0) or 0,
            height=s.get("height", 0) or 0,
            **_display_from_ffprobe(s),
        ))
    return out


def tracks(path):
    """Return (tracks, source). Uses mkvmerge IDs when available."""
    result = _tracks_mkvmerge(path)
    if result is not None:
        return result, "mkvmerge"
    return _tracks_ffprobe(path), "ffprobe"


def media_info(path):
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    trk, src = tracks(path)
    return MediaInfo(
        path=path,
        duration=duration(path),
        chapters=chapters(path),
        tracks=trk,
        track_id_source=src,
    )


def frame_at_or_after(path, t, window=4.0):
    """First video frame (any type) whose timestamp is at or after t."""
    return keyframe_at_or_after(path, t, window=window, keys_only=False)


def keyframe_at_or_after(path, t, window=10.0, max_window=160.0, keys_only=True):
    """Find the first video keyframe at or after source time t.

    Only reads a small window of the file around t, so it is fast even
    for big Blu-ray rips. Returns None if no keyframe could be found.
    """
    if t <= 0:
        return 0.0
    start = max(0.0, t - 1.0)
    while window <= max_window:
        data = _ffprobe_json(
            path,
            "-select_streams", "v:0",
            "-read_intervals", f"{start:.3f}%+{window:.3f}",
            "-show_entries", "packet=pts_time,flags",
        )
        keys = []
        for p in data.get("packets", []):
            pts = p.get("pts_time")
            if pts in (None, "N/A"):
                continue
            if not keys_only or "K" in (p.get("flags") or ""):
                keys.append(float(pts))
        after = [k for k in keys if k >= t - 0.001]
        if after:
            return min(after)
        window *= 2
    return None
