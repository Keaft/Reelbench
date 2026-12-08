"""Join several disc rips into one movie, cut out unwanted parts, and keep
subtitles and chapters lined up.

How it works
------------
1. Probe every disc (duration, tracks, chapters).
2. Turn your cuts into "keep" ranges on the joined timeline and snap each
   cut to the next video keyframe (mkvmerge can only cut on keyframes, and
   doing it ourselves means we know exactly where the cuts will land).
3. mkvmerge appends the discs and keeps only those ranges in ONE pass, with
   no re-encoding. Because mkvmerge does the cutting, every audio and
   subtitle track is cut at the same place as the video.
4. The chapters from all discs are shifted to the joined timeline, carried
   through the cuts, written as a chapter file, and put into the result with
   mkvpropedit.
"""

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import avidemux, chapters as chapter_io, probe, tools
from .timecode import fmt, fmt_mkv, parse_range
from .timeline import (
    Joined, Range, joined_chapters, keeps_from_removes, merge_ranges, clip,
    output_duration, remap_chapters, removes_from_keeps, snap_ranges,
)

_LANG_ALIASES = {
    "en": "eng", "es": "spa", "fr": "fre", "fra": "fre", "de": "ger", "deu": "ger",
    "ja": "jpn", "it": "ita", "pt": "por", "zh": "chi", "zho": "chi", "ko": "kor",
}


def _norm_lang(code):
    code = (code or "und").lower().split("-")[0]
    return _LANG_ALIASES.get(code, code)


@dataclass
class TrackRules:
    languages: list = field(default_factory=list)   # empty = keep all languages
    drop_commentary: bool = False
    drop_ids: list = field(default_factory=list)     # same IDs dropped from every disc
    subtitle_languages: list = None                  # None = same as `languages`


@dataclass
class Job:
    inputs: list
    output: Path
    removes: list = field(default_factory=list)      # (disc_or_None, start, end)
    keeps: list = field(default_factory=list)        # (disc_or_None, start, end)
    tracks: TrackRules = field(default_factory=TrackRules)
    snap: bool = True
    chapter_min_gap: float = 1.0
    chapter_renumber: str = "auto"
    chapter_language: str = "eng"
    title: str = None
    track_plan: dict = None   # editable plan (see tracks.py) for disc 1's layout
    aspect: str = None        # shape of the final picture, e.g. '16:9' (None = keep the source's)
    aspect_square: bool = False   # render mode: resize to square pixels instead of just flagging


@dataclass
class Plan:
    job: Job
    infos: list
    joined: Joined
    keeps: list
    removes: list
    snapped_moves: list
    chapters_in: list
    chapters_out: list
    kept_tracks: list      # per disc: list of Track
    dropped_tracks: list   # per disc: list of (Track, reason)
    warnings: list
    mkvmerge_args: list = field(default_factory=list)
    disc_plans: list = field(default_factory=list)  # per-disc track plan

    @property
    def out_duration(self):
        return output_duration(self.keeps)


# ----------------------------------------------------------------------
# Building a job
# ----------------------------------------------------------------------

def job_from_avidemux(project_path, inputs=None, output=None):
    """Create a Job from an Avidemux project. `inputs` overrides the file
    paths saved in the project (handy if the files have moved)."""
    proj = avidemux.load(project_path)
    videos = [Path(p) for p in (inputs or proj.videos)]
    if len(videos) != len(proj.videos):
        raise ValueError(
            f"The project uses {len(proj.videos)} video(s) but {len(videos)} input(s) were given."
        )
    keeps = [(ref, s, e) for ref, s, e in proj.segments]
    out = Path(output) if output else videos[0].with_name(videos[0].stem + " - joined.mkv")
    job = Job(inputs=videos, output=out, keeps=keeps)
    job._avidemux = True
    return job


def job_from_file(path):
    """Load a job description (JSON). Relative paths are relative to the job file."""
    path = Path(path)
    base = path.parent
    data = json.loads(path.read_text(encoding="utf-8"))
    rel_base = base

    def rel(p):
        p = Path(p).expanduser()
        return p if p.is_absolute() else (base / p)

    if data.get("avidemux"):
        job = job_from_avidemux(
            rel(data["avidemux"]),
            inputs=[rel(p) for p in data["inputs"]] if data.get("inputs") else None,
            output=rel(data["output"]) if data.get("output") else None,
        )
    else:
        job = Job(inputs=[rel(p) for p in data["inputs"]], output=rel(data["output"]))
        job.removes = [parse_range(r) for r in data.get("remove", [])]
        job.keeps = [parse_range(r) for r in data.get("keep", [])]

    t = data.get("tracks", {})
    job.tracks = TrackRules(
        languages=t.get("languages", []),
        drop_commentary=t.get("drop_commentary", False),
        drop_ids=t.get("drop", []),
    )
    job.aspect = data.get("aspect") or job.aspect
    job.aspect_square = bool(data.get("aspect_square", job.aspect_square))
    c = data.get("chapters", {})
    job.chapter_min_gap = float(c.get("min_gap", job.chapter_min_gap))
    job.chapter_renumber = c.get("renumber", job.chapter_renumber)
    job.chapter_language = c.get("language", job.chapter_language)
    job.snap = data.get("snap_to_keyframes", True)
    job.title = data.get("title")
    job.extra = data
    job.base_dir = rel_base
    return job


# ----------------------------------------------------------------------
# Planning
# ----------------------------------------------------------------------

def _select_tracks(info, rules):
    wanted_audio = {_norm_lang(l) for l in rules.languages}
    sub_langs = rules.languages if rules.subtitle_languages is None else rules.subtitle_languages
    wanted_subs = {_norm_lang(l) for l in sub_langs}
    kept, dropped = [], []
    for t in info.tracks:
        reason = None
        wanted = wanted_audio if t.type == "audio" else wanted_subs
        if t.id in rules.drop_ids:
            reason = "dropped by ID"
        elif t.type == "audio" and rules.drop_commentary and "comment" in t.name.lower():
            reason = "commentary"
        elif t.type in ("audio", "subtitles") and wanted and _norm_lang(t.language) not in wanted:
            reason = f"language {t.language}"
        (dropped if reason else kept).append((t, reason) if reason else t)

    # Never end up with no audio because of a language filter (e.g. tracks tagged 'und').
    if not any(t.type == "audio" for t in kept) and any(t.type == "audio" for t in info.tracks):
        restored = [(t, r) for t, r in dropped if t.type == "audio" and r.startswith("language")]
        if restored:
            for t, r in restored:
                dropped.remove((t, r))
                kept.append(t)
            kept.sort(key=lambda t: t.id)
            return kept, dropped, True
    return kept, dropped, False


def _avidemux_keeps(job, joined):
    """Clean up Avidemux segment times (they can be a hair off the file edges)."""
    out = []
    for ref, s, e in job.keeps:
        dur = joined.durations[ref]
        if s < 0.25:
            s = 0.0
        if e > dur - 0.5:
            e = dur
        out.append(Range(joined.to_joined(ref, s), joined.to_joined(ref, e)))

    for a, b in zip(out, out[1:]):
        if b.start < a.start:
            raise ValueError(
                "The Avidemux project has segments in a different order than the source. "
                "Reordering scenes isn't supported - only removing parts."
            )
    return merge_ranges(out, gap=0.05)


def build_plan(job):
    warnings = []
    infos = [probe.media_info(p) for p in job.inputs]
    joined = Joined([i.duration for i in infos])

    # --- what to keep ---------------------------------------------------
    if getattr(job, "_avidemux", False):
        keeps = _avidemux_keeps(job, joined)
    elif job.keeps:
        keeps = merge_ranges(clip(
            [Range(joined.to_joined(d, s), joined.to_joined(d, e)) for d, s, e in job.keeps],
            joined.total))
    else:
        removes = [Range(joined.to_joined(d, s), joined.to_joined(d, e)) for d, s, e in job.removes]
        keeps = keeps_from_removes(removes, joined.total)

    if not keeps:
        raise ValueError("Those cuts remove the entire movie.")

    # --- keyframe snapping -------------------------------------------------
    snapped_moves = []
    if job.snap:
        cache = {}

        def snap(t):
            if joined.is_disc_boundary(t) or t <= 0:
                return t
            if t in cache:
                return cache[t]
            disc, local = joined.locate(t)
            if job.snap == "frame":
                kf = probe.frame_at_or_after(infos[disc].path, local)
            else:
                kf = probe.keyframe_at_or_after(infos[disc].path, local)
            if kf is None:
                warnings.append(f"No frame found after {fmt(t)}; cut left as typed.")
                new = t
            else:
                new = min(joined.offsets[disc] + kf, joined.offsets[disc] + infos[disc].duration)
            if abs(new - t) > 0.0005:
                snapped_moves.append((t, new))
            cache[t] = new
            return new

        keeps = snap_ranges(keeps, snap)

    removes = removes_from_keeps(keeps, joined.total)

    # --- chapters ------------------------------------------------------
    chapters_in = joined_chapters([i.chapters for i in infos], joined)
    chapters_out = remap_chapters(chapters_in, keeps,
                                  min_gap=job.chapter_min_gap,
                                  renumber=job.chapter_renumber)

    # --- tracks -------------------------------------------------------------
    kept_tracks, dropped_tracks = [], []
    for info in infos:
        k, d, restored = _select_tracks(info, job.tracks)
        if restored:
            warnings.append(f"{info.path.name}: no audio matched the language filter, so all audio was kept.")
        kept_tracks.append(k)
        dropped_tracks.append(d)

    disc_plans = []
    if job.track_plan:
        from . import tracks as tracks_mod
        kept_tracks, dropped_tracks = [], []
        for n, info in enumerate(infos):
            dp = tracks_mod.adapt_plan(job.track_plan, info.tracks)
            if dp is None:       # different layout (typical for raw re-rips): pair up the equivalent tracks
                dp, notes = tracks_mod.match_plan(job.track_plan, info.tracks)
                warnings.append(f"Disc {n + 1} ({info.path.name}) has a different track layout than disc 1; "
                                "its matching tracks were chosen automatically" +
                                (": " + "; ".join(notes) if notes else "."))
            disc_plans.append(dp)
            keep_ids = {t["id"] for t in dp["tracks"] if t["keep"]}
            kept_tracks.append([t for t in info.tracks if t.id in keep_ids])
            dropped_tracks.append([(t, "unchecked") for t in info.tracks if t.id not in keep_ids])
    else:
        for info, k in zip(infos, kept_tracks):
            keep_ids = {t.id for t in k}
            from . import tracks as tracks_mod
            dp = {"tracks": [dict(tracks_mod.spec_from_track(t), keep=t.id in keep_ids)
                             for t in info.tracks], "chapters": True, "tags": True}
            disc_plans.append(dp)

    loose = getattr(job, "loose_audio", False)     # re-encoding: sources needn't share a codec
    sigf = (lambda t: (t.type, t.signature()[1:] if t.type == "subtitles" else None)) if loose else (lambda t: t.signature())
    first_sig = [sigf(t) for t in kept_tracks[0]]
    for i, k in enumerate(kept_tracks[1:], start=1):
        sig = [sigf(t) for t in k]
        if sig != first_sig:
            a = "\n      ".join(t.describe() for t in kept_tracks[0])
            b = "\n      ".join(t.describe() for t in k)
            raise ValueError(
                "The discs don't have matching tracks, so they can't be appended.\n"
                f"  Disc 1 keeps:\n      {a}\n  Disc {i + 1} keeps:\n      {b}\n"
                "Use track rules (languages / drop) so both discs keep the same kinds of tracks in the same order."
            )
        for t0, t1 in zip(kept_tracks[0], k):
            if _norm_lang(t0.language) != _norm_lang(t1.language):
                warnings.append(
                    f"Track language differs between disc 1 ({t0.describe()}) and disc {i + 1} ({t1.describe()})."
                )

    if any(i.track_id_source != "mkvmerge" for i in infos):
        warnings.append("mkvmerge wasn't found, so track IDs come from ffprobe (preview only).")

    if job.track_plan and not job.track_plan.get("chapters", True):
        chapters_out = []
    plan = Plan(job, infos, joined, keeps, removes, snapped_moves, chapters_in,
                chapters_out, kept_tracks, dropped_tracks, warnings)
    plan.disc_plans = disc_plans
    return plan


# ----------------------------------------------------------------------
# mkvmerge command
# ----------------------------------------------------------------------

def _aspect_args(plan):
    """--display-dimensions for the first disc's video: changes the flag only, no re-encode."""
    from . import aspect
    dar = aspect.parse(plan.job.aspect)
    v = next((t for t in plan.kept_tracks[0] if t.type == "video"), None)
    if dar is None or v is None or not v.height:
        return []
    dw, dh = aspect.display_size(dar, v.height)
    return ["--display-dimensions", f"{v.id}:{dw}x{dh}"]


def mkvmerge_args(plan, tmp_output):
    args = ["--output", str(tmp_output)]
    title = plan.job.title or plan.job.output.stem
    args += ["--title", title]

    from . import tracks as tracks_mod
    for i, info in enumerate(plan.infos):
        dp = dict(plan.disc_plans[i], chapters=False)  # chapters are added afterwards
        args += tracks_mod.mkvmerge_input_args(dp, tracks_mod.ids_by_type(info.tracks),
                                               with_properties=(i == 0))
        if i == 0 and plan.job.aspect:
            args += _aspect_args(plan)
        if i > 0:
            args.append("+")
        args += ["(", str(info.path), ")"]

    # Explicit append mapping: k-th kept track of disc i -> k-th kept track of disc i-1
    if len(plan.infos) > 1:
        mapping = []
        for i in range(1, len(plan.infos)):
            for src, dst in zip(plan.kept_tracks[i], plan.kept_tracks[i - 1]):
                mapping.append(f"{i}:{src.id}:{i - 1}:{dst.id}")
        args += ["--append-to", ",".join(mapping)]

    whole = len(plan.keeps) == 1 and plan.keeps[0].start <= 0.0005 and \
        plan.keeps[0].end >= plan.joined.total - 0.0005
    if not whole:
        parts = []
        for n, r in enumerate(plan.keeps):
            end = "" if r.end >= plan.joined.total - 0.0005 else fmt_mkv(r.end)
            parts.append(("+" if n else "") + f"{fmt_mkv(r.start)}-{end}")
        args += ["--split", "parts:" + ",".join(parts)]
    return args


# ----------------------------------------------------------------------
# Reporting
# ----------------------------------------------------------------------

def describe(plan):
    j = plan.joined
    lines = []
    w = lines.append

    w("=" * 70)
    w("Join & Cut plan")
    w("=" * 70)
    w("")
    for n, info in enumerate(plan.infos):
        w(f"Disc {n + 1}: {info.path.name}")
        w(f"  length {fmt(info.duration)}   starts at {fmt(j.offsets[n])} on the joined timeline")
        w(f"  {len(info.chapters)} chapters, {len(info.tracks)} tracks")
    w(f"Joined length: {fmt(j.total)}")
    if plan.job.aspect:
        from . import aspect
        w(f"Picture shape: shown as {aspect.label(aspect.parse(plan.job.aspect))}")
    w("")

    def where(t):
        d, local = j.locate(t)
        return f"{fmt(t)}  (disc {d + 1} @ {fmt(local)})"

    w("Removing:")
    if plan.removes:
        for r in plan.removes:
            w(f"  - {where(r.start)}  ->  {where(r.end)}   [{fmt(r.length)}]")
    else:
        w("  nothing")
    if plan.snapped_moves:
        w("")
        what = "frame" if plan.job.snap == "frame" else "keyframe"
        w(f"Cut points moved to the start of the next {what}:")
        for a, b in plan.snapped_moves:
            w(f"  {fmt(a)} -> {fmt(b)}  (+{b - a:.3f}s)")
    w("")
    w(f"Output length: {fmt(plan.out_duration)}  (removed {fmt(j.total - plan.out_duration)})")
    w("")

    w("Tracks:")
    for n, (k, d) in enumerate(zip(plan.kept_tracks, plan.dropped_tracks)):
        w(f"  Disc {n + 1}:")
        for t in k:
            w(f"    keep  {t.describe()}")
        for t, reason in d:
            w(f"    drop  {t.describe()}   ({reason})")
    w("")

    w(f"Chapters: {len(plan.chapters_in)} in -> {len(plan.chapters_out)} out")
    for c in plan.chapters_out:
        src = where(c.origin)
        note = "  (moved to cut point)" if c.moved else ""
        w(f"  {fmt(c.time)}  {c.title:<24} from {src}{note}")
    w("")

    if plan.warnings:
        w("Warnings:")
        for msg in plan.warnings:
            w(f"  ! {msg}")
        w("")
    return "\n".join(lines)


# ----------------------------------------------------------------------
# Execution
# ----------------------------------------------------------------------

def execute(plan, keep_work=False, overwrite=False, log=print):
    out = plan.job.output
    if out.exists() and not overwrite:
        raise FileExistsError(f"{out} already exists (use --overwrite to replace it).")

    mkvmerge = tools.require("mkvmerge")
    mkvpropedit = tools.require("mkvpropedit")

    work = out.parent / f".reelbench-work-{out.stem}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    tmp_out = work / "joined.mkv"
    args = mkvmerge_args(plan, tmp_out)
    opts_file = work / "mkvmerge-options.json"
    opts_file.write_text(json.dumps(args, indent=2), encoding="utf-8")
    chapters_file = chapter_io.write_xml(plan.chapters_out, work / "chapters.xml",
                                         plan.job.chapter_language)

    log("Running mkvmerge (no re-encoding)...")
    result = tools.run([mkvmerge, f"@{opts_file}"], capture=False, check=False)
    if result.returncode >= 2:
        raise RuntimeError(f"mkvmerge failed (exit {result.returncode}). Work files kept in {work}")
    if result.returncode == 1:
        log("mkvmerge finished with warnings (see above).")

    produced = sorted(work.glob("joined*.mkv"))
    if len(produced) != 1:
        raise RuntimeError(
            f"Expected one output file from mkvmerge, found {len(produced)} in {work}. "
            "Work files kept for inspection."
        )
    produced = produced[0]

    if plan.chapters_out:
        log("Writing chapters...")
        tools.run([mkvpropedit, str(produced), "--chapters", str(chapters_file)])

    if out.exists():
        out.unlink()
    shutil.move(str(produced), str(out))

    # --- verify ------------------------------------------------------------
    actual = probe.duration(out)
    diff = actual - plan.out_duration
    log(f"Done: {out}")
    log(f"  expected length {fmt(plan.out_duration)}, got {fmt(actual)} ({diff:+.3f}s)")
    if abs(diff) > 1.5:
        log("  ! Length is off by more than 1.5s - spot-check the cut points and chapters.")
    got_chapters = len(probe.chapters(out))
    if got_chapters != len(plan.chapters_out):
        log(f"  ! Expected {len(plan.chapters_out)} chapters, file has {got_chapters}.")

    if keep_work:
        log(f"  work files kept in {work}")
    else:
        shutil.rmtree(work, ignore_errors=True)
    return out
