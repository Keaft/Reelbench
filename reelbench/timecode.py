"""Parsing and formatting of timestamps.

Accepted input forms:
    90          -> 90 seconds
    90.5        -> 90.5 seconds
    1:30        -> 1 minute 30 seconds
    1:02:03.250 -> 1 hour 2 minutes 3.25 seconds
"""

import re

_TC = re.compile(r"^\s*(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)\s*$")


def parse(text):
    """Parse a timestamp into seconds (float)."""
    if isinstance(text, (int, float)):
        return float(text)

    text = str(text).strip()
    match = _TC.match(text)
    if not match:
        raise ValueError(f"Not a valid timestamp: {text!r}")

    a, b, secs = match.groups()
    if a is not None and b is not None:
        hours, minutes = int(a), int(b)
    elif a is not None:
        hours, minutes = 0, int(a)
    else:
        hours, minutes = 0, 0

    return hours * 3600 + minutes * 60 + float(secs)


def fmt(seconds, decimals=3):
    """Format seconds as H:MM:SS.mmm (human display)."""
    sign = "-" if seconds < 0 else ""
    seconds = abs(seconds)
    total_ms = round(seconds * 10**decimals)
    whole, frac = divmod(total_ms, 10**decimals)
    hours, rem = divmod(whole, 3600)
    minutes, secs = divmod(rem, 60)
    if decimals:
        return f"{sign}{hours}:{minutes:02d}:{secs:02d}.{frac:0{decimals}d}"
    return f"{sign}{hours}:{minutes:02d}:{secs:02d}"


def fmt_mkv(seconds):
    """Format seconds as HH:MM:SS.nnnnnnnnn (Matroska / mkvmerge style)."""
    total_ns = round(max(seconds, 0) * 1_000_000_000)
    whole, ns = divmod(total_ns, 1_000_000_000)
    hours, rem = divmod(whole, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ns:09d}"


def parse_range(text):
    """Parse 'START-END' into (start, end) seconds.

    Optionally prefixed with a disc number: 'd2@0:05:00-0:06:10'
    meaning the times are relative to disc 2 instead of the joined movie.
    Returns (disc_index_or_None, start, end). Disc index is 0-based.
    """
    text = text.strip()
    disc = None
    m = re.match(r"^d(\d+)@(.+)$", text, re.IGNORECASE)
    if m:
        disc = int(m.group(1)) - 1
        if disc < 0:
            raise ValueError(f"Disc numbers start at 1: {text!r}")
        text = m.group(2)

    # Split on the '-' that separates the two times
    parts = text.split("-")
    if len(parts) != 2:
        raise ValueError(f"Range must look like START-END: {text!r}")

    start, end = parse(parts[0]), parse(parts[1])
    if end <= start:
        raise ValueError(f"Range end must be after start: {text!r}")
    return disc, start, end
