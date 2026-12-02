"""Import cut points from an Avidemux project file.

In Avidemux: open disc 1, File > Append disc 2, make your cuts (in Copy mode),
then File > Project Script > Save As Project. The saved .py file lists the
segments you kept, e.g.

    adm.loadVideo("/rips/Movie/disc1.mkv")
    adm.appendVideo("/rips/Movie/disc2.mkv")
    adm.clearSegments()
    adm.addSegment(0, 0, 3456789000)          # (video index, start us, length us)
    adm.addSegment(0, 3500000000, 1200000000)
    adm.addSegment(1, 0, 2900000000)

Times are microseconds, relative to the start of that video.
"""

import re
from dataclasses import dataclass
from pathlib import Path

_STR = r'"((?:[^"\\]|\\.)*)"'
_LOAD = re.compile(r"adm\.loadVideo\(\s*" + _STR + r"\s*\)")
_APPEND = re.compile(r"adm\.appendVideo\(\s*" + _STR + r"\s*\)")
_SEGMENT = re.compile(r"adm\.addSegment\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)")


@dataclass
class AvidemuxProject:
    videos: list      # paths as written in the project
    segments: list    # (video_index, start_seconds, end_seconds)


def _unescape(s):
    return re.sub(r"\\(.)", r"\1", s)


def parse(text):
    videos = []
    for line in text.splitlines():
        m = _LOAD.search(line) or _APPEND.search(line)
        if m:
            videos.append(_unescape(m.group(1)))

    segments = []
    for ref, start, length in _SEGMENT.findall(text):
        ref, start, length = int(ref), int(start), int(length)
        segments.append((ref, start / 1_000_000, (start + length) / 1_000_000))

    if not videos:
        raise ValueError("No loadVideo() line found - is this an Avidemux project file?")
    if not segments:
        raise ValueError("No addSegment() lines found in the Avidemux project.")
    for ref, _, _ in segments:
        if ref >= len(videos):
            raise ValueError(f"Segment refers to video #{ref} but only {len(videos)} are loaded.")
    return AvidemuxProject(videos, segments)


def load(path):
    return parse(Path(path).read_text(encoding="utf-8", errors="replace"))
