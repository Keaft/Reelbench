"""Black-bar detection (for 'fake widescreen' discs)."""

import re

from . import tools

_CROP = re.compile(r"crop=(\d+):(\d+):(\d+):(\d+)")


def detect(path, duration, width, height, samples=10, limit=24):
    """Sample the movie and return (w, h, x, y) covering the picture in every
    sample, or None if there are no real black bars."""
    ffmpeg = tools.require("ffmpeg")
    boxes = []
    for i in range(samples):
        t = duration * (i + 1) / (samples + 1)
        result = tools.run([
            ffmpeg, "-hide_banner", "-ss", f"{t:.2f}", "-i", str(path), "-t", "2",
            "-map", "0:v:0", "-vf", f"cropdetect=limit={limit}:round=2:reset=0",
            "-f", "null", "-",
        ], check=False)
        found = _CROP.findall(result.stderr or "")
        if found:
            w, h, x, y = map(int, found[-1])
            if w > 0 and h > 0:
                boxes.append((x, y, x + w, y + h))

    if not boxes:
        return None

    # Union of all samples: never cut off picture that shows up in any scene.
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[2] for b in boxes)
    y1 = max(b[3] for b in boxes)
    w, h = x1 - x0, y1 - y0
    w -= w % 2
    h -= h % 2

    if w >= width * 0.98 and h >= height * 0.98:
        return None
    return (w, h, x0, y0)


def from_tblr(top, bottom, left, right, width, height):
    w, h = width - left - right, height - top - bottom
    if (top, bottom, left, right) == (0, 0, 0, 0):
        return None
    return (w - w % 2, h - h % 2, left, top)
