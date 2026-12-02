"""Pure timeline math: joining discs, turning cuts into keep-ranges,
mapping times through cuts, and remapping chapters.

Nothing in this module touches files or runs programs, so it is easy to test.

Terminology
-----------
source time   : time inside one disc file
joined time   : time on the timeline of all discs appended back-to-back
output time   : time in the finished movie after the cuts are removed
"""

import re
from dataclasses import dataclass, field

EPS = 0.0005  # half a millisecond


@dataclass(frozen=True)
class Range:
    start: float
    end: float

    @property
    def length(self):
        return self.end - self.start

    def contains(self, t):
        return self.start - EPS <= t < self.end - EPS


@dataclass
class Chapter:
    time: float
    title: str = ""
    origin: float = None  # joined-time the chapter came from (for tie-breaking)
    moved: bool = False   # True if it sat inside a removed part and was moved

    def __post_init__(self):
        if self.origin is None:
            self.origin = self.time


@dataclass
class Joined:
    """Discs appended one after another."""

    durations: list
    offsets: list = field(init=False)
    total: float = field(init=False)

    def __post_init__(self):
        self.offsets = []
        running = 0.0
        for d in self.durations:
            self.offsets.append(running)
            running += d
        self.total = running

    def to_joined(self, disc, t):
        if disc is None:
            return t
        if not 0 <= disc < len(self.durations):
            raise ValueError(f"There is no disc {disc + 1}")
        return self.offsets[disc] + t

    def locate(self, t):
        """Return (disc_index, source_time) for a joined time."""
        for i in range(len(self.durations) - 1, -1, -1):
            if t >= self.offsets[i] - EPS:
                return i, max(0.0, t - self.offsets[i])
        return 0, 0.0

    def is_disc_boundary(self, t):
        return any(abs(t - off) < EPS for off in self.offsets) or abs(t - self.total) < EPS


def merge_ranges(ranges, gap=EPS):
    """Sort and merge overlapping/touching ranges."""
    out = []
    for r in sorted(ranges, key=lambda r: r.start):
        if out and r.start <= out[-1].end + gap:
            out[-1] = Range(out[-1].start, max(out[-1].end, r.end))
        else:
            out.append(r)
    return out


def clip(ranges, total):
    out = []
    for r in ranges:
        s, e = max(0.0, r.start), min(total, r.end)
        if e - s > EPS:
            out.append(Range(s, e))
    return out


def keeps_from_removes(removes, total):
    """Invert a list of removed ranges into the ranges to keep."""
    removes = merge_ranges(clip(removes, total))
    keeps = []
    cursor = 0.0
    for r in removes:
        if r.start - cursor > EPS:
            keeps.append(Range(cursor, r.start))
        cursor = max(cursor, r.end)
    if total - cursor > EPS:
        keeps.append(Range(cursor, total))
    return keeps


def removes_from_keeps(keeps, total):
    keeps = merge_ranges(clip(keeps, total))
    return keeps_from_removes(keeps, total) if keeps else [Range(0.0, total)]


def snap_ranges(keeps, snap):
    """Apply a snapping function (e.g. move to next keyframe) to every
    boundary, then re-merge in case two ranges now touch."""
    snapped = []
    for r in keeps:
        s, e = snap(r.start), snap(r.end)
        if e - s > EPS:
            snapped.append(Range(s, e))
    return merge_ranges(snapped)


def output_duration(keeps):
    return sum(r.length for r in keeps)


def map_time(t, keeps):
    """Map a joined time to output time.

    Returns (output_time, moved). If t falls inside a removed part it is
    moved forward to the start of the next kept range (moved=True).
    Returns (None, True) if nothing is kept after t.
    """
    elapsed = 0.0
    for r in keeps:
        if t < r.start - EPS:
            return elapsed, True  # inside the gap before this range
        if r.contains(t):
            return elapsed + (t - r.start), False
        elapsed += r.length
    return None, True


_GENERIC = re.compile(r"^\s*(chapter\s*\d+|\d+)?\s*$", re.IGNORECASE)


def titles_are_generic(chapters):
    return all(_GENERIC.match(c.title or "") for c in chapters)


def joined_chapters(per_disc, joined, boundary_gap=1.0):
    """Combine each disc's chapter list onto the joined timeline.

    per_disc: list (one per disc) of lists of Chapter in source time.
    A chapter is guaranteed at the start of every disc.
    """
    out = []
    for i, chapters in enumerate(per_disc):
        off = joined.offsets[i]
        disc_chaps = sorted(chapters, key=lambda c: c.time)
        if not disc_chaps or disc_chaps[0].time > boundary_gap:
            disc_chaps.insert(0, Chapter(0.0, ""))
        for c in disc_chaps:
            t = off + c.time
            out.append(Chapter(t, c.title, origin=t))
    return out


def remap_chapters(chapters, keeps, min_gap=1.0, renumber="auto"):
    """Carry chapters through the cuts.

    * Chapters in kept parts shift earlier by however much was removed before them.
    * Chapters inside a removed part move to the next cut point (where the
      story resumes), because that is where the scene they mark now begins.
    * Chapters closer together than min_gap are collapsed; the one whose
      original position is latest wins, since it describes what plays next.
    * A chapter is always placed at 0:00.
    * renumber: 'auto' renumbers only if all titles are generic
      ("Chapter 07"), 'always', or 'never'.
    """
    mapped = []
    for c in sorted(chapters, key=lambda c: c.origin):
        t, moved = map_time(c.time, keeps)
        if t is None:
            continue
        mapped.append(Chapter(t, c.title, origin=c.origin, moved=moved))

    mapped.sort(key=lambda c: (c.time, c.origin))

    result = []
    for c in mapped:
        if result and c.time - result[-1].time < min_gap:
            prev = result[-1]
            if c.origin >= prev.origin:
                # keep the earlier position, later chapter's identity
                result[-1] = Chapter(prev.time, c.title, origin=c.origin,
                                     moved=c.moved and prev.moved)
            continue
        result.append(c)

    if result and result[0].time > EPS:
        if result[0].time < min_gap:
            result[0] = Chapter(0.0, result[0].title, result[0].origin, result[0].moved)
        else:
            result.insert(0, Chapter(0.0, "", origin=0.0))
    elif not result and keeps:
        result.append(Chapter(0.0, "", origin=0.0))

    do_renumber = renumber == "always" or (renumber == "auto" and titles_are_generic(result))
    if do_renumber:
        for n, c in enumerate(result, start=1):
            c.title = f"Chapter {n:02d}"
    else:
        for n, c in enumerate(result, start=1):
            if not c.title.strip():
                c.title = f"Chapter {n:02d}"

    return result
