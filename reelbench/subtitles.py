"""Cutting and re-timing subtitle tracks so they follow the cuts.

Each disc's subtitle track is extracted to a file, every subtitle is moved to
its new position on the output timeline (or dropped if it was in a removed
part), and the discs are merged back into one file per track.

Supported formats
-----------------
SRT  (text)        - subtitles crossing a cut are trimmed to the cut.
ASS/SSA (text)     - same as SRT; styles/header come from disc 1.
PGS  (.sup, Blu-ray pictures)
                   - a subtitle still on screen at a cut is cleared at the cut,
                     and one that started inside a removed part but is still
                     showing when the movie resumes is re-shown at the resume point.
VobSub (.idx/.sub, DVD pictures)
                   - subtitles that start inside a removed part are dropped.
                     (Their on-screen duration is stored inside the picture
                     data, so one shown just before a cut can linger up to a
                     few seconds past it.)
"""

import re
import struct
from dataclasses import dataclass
from pathlib import Path

from . import tools

EPS = 0.0005
MIN_EVENT = 0.04  # seconds; shorter leftovers from trimming are dropped


# ----------------------------------------------------------------------
# Time mapping for one disc
# ----------------------------------------------------------------------

@dataclass(frozen=True)
class Piece:
    """A kept stretch of one disc: source [start, end) lands at output time `out`."""
    disc: int
    start: float
    end: float
    out: float

    @property
    def length(self):
        return self.end - self.start


class DiscMap:
    def __init__(self, pieces):
        self.pieces = sorted(pieces, key=lambda p: p.start)

    def map(self, t):
        for p in self.pieces:
            if p.start - EPS <= t < p.end - EPS:
                return p.out + (t - p.start)
        return None

    def piece_for(self, t):
        for p in self.pieces:
            if p.start - EPS <= t < p.end - EPS:
                return p
        return None

    def clip(self, a, b):
        """Map a source interval to zero or more output intervals."""
        out = []
        for p in self.pieces:
            s, e = max(a, p.start), min(b, p.end)
            if e - s >= MIN_EVENT:
                out.append((p.out + s - p.start, p.out + e - p.start))
        return out


# ----------------------------------------------------------------------
# Format detection / extraction
# ----------------------------------------------------------------------

def kind_of(track):
    """'srt' | 'ass' | 'sup' | 'idx' | None"""
    cid = (getattr(track, "codec_id", "") or "").upper()
    codec = (track.codec or "").lower()
    if cid in ("S_TEXT/UTF8", "S_TEXT/ASCII") or codec in ("subrip", "srt", "subrip/srt"):
        return "srt"
    if cid in ("S_TEXT/ASS", "S_TEXT/SSA") or codec in ("ass", "ssa", "substationalpha"):
        return "ass"
    if cid == "S_HDMV/PGS" or codec in ("hdmv_pgs_subtitle", "hdmv pgs", "pgs"):
        return "sup"
    if cid == "S_VOBSUB" or codec in ("dvd_subtitle", "vobsub"):
        return "idx"
    return None


def extract(info, subtitle_tracks, workdir, disc_no):
    """Extract subtitle tracks of one disc. Returns {track_id: Path}."""
    targets = {}
    for t in subtitle_tracks:
        kind = kind_of(t)
        if not kind:
            raise ValueError(
                f"{info.path.name}: subtitle track {t.describe()} is a format "
                "Reelbench can't re-time yet. Drop it with --drop-track."
            )
        targets[t.id] = workdir / f"disc{disc_no}-track{t.id}.{kind}"

    if not targets:
        return {}

    mkvextract = tools.find("mkvextract")
    if mkvextract and info.track_id_source == "mkvmerge":
        spec = [f"{tid}:{path}" for tid, path in targets.items()]
        tools.run([mkvextract, str(info.path), "tracks", *spec])
        return targets

    # ffmpeg fallback (no VobSub: ffmpeg can't write .idx/.sub)
    ffmpeg = tools.require("ffmpeg")
    all_subs = [t for t in info.tracks if t.type == "subtitles"]
    for t in subtitle_tracks:
        if kind_of(t) == "idx":
            raise tools.ToolMissing("DVD (VobSub) subtitles need mkvextract from MKVToolNix.")
        rel = all_subs.index(t)
        tools.run([ffmpeg, "-v", "error", "-y", "-copyts", "-i", str(info.path),
                   "-map", f"0:s:{rel}", "-c", "copy", str(targets[t.id])])
    return targets


# ----------------------------------------------------------------------
# SRT
# ----------------------------------------------------------------------

_SRT_TIME = re.compile(
    r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def _srt_t(h, m, s, ms):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000


def _srt_fmt(t):
    ms = round(max(t, 0) * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def parse_srt(text):
    events = []
    text = text.lstrip("﻿").replace("\r\n", "\n")
    for block in re.split(r"\n\s*\n", text):
        lines = block.strip("\n").split("\n")
        for i, line in enumerate(lines):
            m = _SRT_TIME.search(line)
            if m:
                g = m.groups()
                events.append((_srt_t(*g[:4]), _srt_t(*g[4:]), "\n".join(lines[i + 1:])))
                break
    return events


def write_srt(events):
    out = []
    for n, (a, b, body) in enumerate(sorted(events, key=lambda e: e[0]), start=1):
        out.append(f"{n}\n{_srt_fmt(a)} --> {_srt_fmt(b)}\n{body}\n")
    return "\n".join(out)


def retime_text_events(events, dmap):
    out = []
    for a, b, body in events:
        for oa, ob in dmap.clip(a, b):
            out.append((oa, ob, body))
    return out


# ----------------------------------------------------------------------
# ASS / SSA
# ----------------------------------------------------------------------

_ASS_TIME = re.compile(r"^(\d+):(\d+):(\d+)\.(\d+)$")


def _ass_t(s):
    h, m, sec, cs = _ASS_TIME.match(s.strip()).groups()
    return int(h) * 3600 + int(m) * 60 + int(sec) + int(cs.ljust(2, "0")[:2]) / 100


def _ass_fmt(t):
    cs = round(max(t, 0) * 100)
    h, cs = divmod(cs, 360_000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def parse_ass(text):
    """Returns (header_lines, events) where events are (start, end, kind, fields_before, fields_after)."""
    header, events = [], []
    in_events = False
    for line in text.lstrip("﻿").splitlines():
        stripped = line.strip()
        if stripped.lower() == "[events]":
            in_events = True
            header.append(line)
            continue
        if in_events and re.match(r"^(Dialogue|Comment):", stripped):
            kind, rest = stripped.split(":", 1)
            fields = rest.lstrip().split(",", 9)
            start, end = _ass_t(fields[1]), _ass_t(fields[2])
            events.append((start, end, kind, fields))
            continue
        if in_events and stripped.startswith("[") and stripped.lower() != "[events]":
            in_events = False
        if not events:
            header.append(line)  # Format: line and everything before events
    return header, events


def retime_ass(events, dmap):
    out = []
    for a, b, kind, fields in events:
        for oa, ob in dmap.clip(a, b):
            f = list(fields)
            f[1], f[2] = _ass_fmt(oa), _ass_fmt(ob)
            out.append((oa, ob, kind, f))
    return out


def write_ass(header, events):
    lines = list(header)
    for _, _, kind, fields in sorted(events, key=lambda e: e[0]):
        lines.append(f"{kind}: " + ",".join(fields))
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------------
# PGS (.sup)
# ----------------------------------------------------------------------

PCS, WDS, END = 0x16, 0x17, 0x80
EPOCH_START, ACQUISITION = 0x80, 0x40


@dataclass
class Segment:
    pts: int
    dts: int
    type: int
    data: bytes

    def to_bytes(self):
        return (b"PG" + struct.pack(">IIBH", self.pts & 0xFFFFFFFF, self.dts & 0xFFFFFFFF,
                                    self.type, len(self.data)) + self.data)


@dataclass
class DisplaySet:
    segments: list

    @property
    def pcs(self):
        for s in self.segments:
            if s.type == PCS:
                return s
        return None

    @property
    def time(self):
        return self.segments[0].pts / 90000

    @property
    def objects(self):
        pcs = self.pcs
        return pcs.data[10] if pcs and len(pcs.data) > 10 else 0

    @property
    def state(self):
        pcs = self.pcs
        return pcs.data[7] if pcs and len(pcs.data) > 7 else 0

    def shifted(self, new_time):
        delta = round(new_time * 90000) - self.segments[0].pts
        return DisplaySet([
            Segment(max(0, s.pts + delta), max(0, s.dts + delta) if s.dts else 0, s.type, s.data)
            for s in self.segments
        ])

    def to_bytes(self):
        return b"".join(s.to_bytes() for s in self.segments)


def parse_sup(data):
    sets, current, i = [], [], 0
    while i + 13 <= len(data):
        if data[i:i + 2] != b"PG":
            raise ValueError(f"Bad PGS data at byte {i}")
        pts, dts, typ, size = struct.unpack(">IIBH", data[i + 2:i + 13])
        current.append(Segment(pts, dts, typ, data[i + 13:i + 13 + size]))
        i += 13 + size
        if typ == END:
            sets.append(DisplaySet(current))
            current = []
    if current:
        sets.append(DisplaySet(current))
    return sets


def _clear_set(template, time):
    """A display set that removes whatever is on screen."""
    pts = round(time * 90000)
    p = template.pcs.data
    comp = (struct.unpack(">H", p[5:7])[0] + 1) & 0xFFFF
    pcs = p[:5] + struct.pack(">H", comp) + bytes([0x00, 0x00, p[9], 0x00])
    segs = [Segment(pts, 0, PCS, pcs)]
    for s in template.segments:
        if s.type == WDS:
            segs.append(Segment(pts, 0, WDS, s.data))
            break
    segs.append(Segment(pts, 0, END, b""))
    return DisplaySet(segs)


def retime_pgs(sets, dmap):
    out = []
    sets = [s for s in sets if s.pcs is not None]
    for p in dmap.pieces:
        inside = [s for s in sets if p.start - EPS <= s.time < p.end - EPS]
        before = [s for s in sets if s.time < p.start - EPS]
        emitted = []

        # Re-show a subtitle that started inside the removed part and is still up.
        if before and p.start > EPS:
            last = before[-1]
            was_removed = dmap.map(last.time) is None
            starts_later = not inside or inside[0].time > p.start + 0.05
            if (was_removed and starts_later and last.objects > 0
                    and last.state in (EPOCH_START, ACQUISITION)):
                emitted.append(last.shifted(p.out))

        for s in inside:
            emitted.append(s.shifted(p.out + (s.time - p.start)))

        # Clear anything still on screen at the end of this piece.
        if emitted and emitted[-1].objects > 0:
            emitted.append(_clear_set(emitted[-1], p.out + p.length - 0.001))

        out.extend(emitted)
    return out


# ----------------------------------------------------------------------
# VobSub (.idx + .sub)
# ----------------------------------------------------------------------

_IDX_TS = re.compile(r"^\s*timestamp:\s*(\d+):(\d+):(\d+):(\d+),\s*filepos:\s*([0-9a-fA-F]+)")


def parse_idx(text):
    header, entries = [], []
    for line in text.lstrip("﻿").splitlines():
        m = _IDX_TS.match(line)
        if m:
            h, mi, s, ms, pos = m.groups()
            entries.append((int(h) * 3600 + int(mi) * 60 + int(s) + int(ms) / 1000, int(pos, 16)))
        elif not entries and not line.lower().startswith("delay:"):
            header.append(line)
    return header, entries


def _idx_fmt(t):
    ms = round(max(t, 0) * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}:{ms:03d}"


def retime_idx(entries, dmap):
    out = []
    for t, pos in entries:
        new = dmap.map(t)
        if new is not None:
            out.append((new, pos))
    return out


def write_idx(header, entries):
    lines = list(header)
    lines += [f"timestamp: {_idx_fmt(t)}, filepos: {pos:09x}" for t, pos in entries]
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------------
# Merge one output track from all discs
# ----------------------------------------------------------------------

def build_track(kind, files, dmaps, out_base):
    """files[i] = extracted file of disc i (or None); dmaps[i] = DiscMap of disc i.
    Writes the merged, re-timed track and returns (path, event_count)."""
    out_path = out_base.with_suffix("." + kind)

    if kind == "srt":
        events = []
        for f, dm in zip(files, dmaps):
            if f:
                events += retime_text_events(parse_srt(f.read_text("utf-8", "replace")), dm)
        out_path.write_text(write_srt(events), encoding="utf-8")
        return out_path, len(events)

    if kind == "ass":
        header, events = None, []
        for f, dm in zip(files, dmaps):
            if f:
                h, ev = parse_ass(f.read_text("utf-8", "replace"))
                header = header or h
                events += retime_ass(ev, dm)
        out_path.write_text(write_ass(header or [], events), encoding="utf-8")
        return out_path, len(events)

    if kind == "sup":
        sets = []
        for f, dm in zip(files, dmaps):
            if f:
                sets += retime_pgs(parse_sup(f.read_bytes()), dm)
        out_path.write_bytes(b"".join(s.to_bytes() for s in sets))
        return out_path, sum(1 for s in sets if s.objects)

    if kind == "idx":
        header, entries, sub_bytes = None, [], bytearray()
        for f, dm in zip(files, dmaps):
            if not f:
                continue
            h, ent = parse_idx(f.read_text("latin-1"))
            header = header or h
            base = len(sub_bytes)
            entries += [(t, pos + base) for t, pos in retime_idx(ent, dm)]
            sub_bytes += f.with_suffix(".sub").read_bytes()
        out_path.with_suffix(".sub").write_bytes(bytes(sub_bytes))
        out_path.write_text(write_idx(header or [], entries), encoding="latin-1")
        return out_path, len(entries)

    raise ValueError(f"Unknown subtitle kind {kind}")
