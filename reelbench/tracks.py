"""Track plans: which tracks to keep, and their names / language / flags.

A plan is plain JSON so the web UI can show and edit it:

    {
      "tracks": [ {"id": 1, "type": "audio", "keep": true, "name": "Surround 5.1",
                   "language": "en", "default": true, "forced": false, ...}, ... ],
      "chapters": true,     # keep chapters
      "tags": false         # keep global/track tags
    }

`default_plan()` applies the house rules (from the MKVToolNix screenshots):

Audio
  * Only the wanted language (English), never commentary.
  * Keep ONE surround track (the first with more than 2 channels, e.g. AC-3 5.1)
    named "Surround 5.1", and ONE stereo track (prefers AAC) named "Stereo".
  * Extra pairs (from a second English source track) are switched off.
  * The surround track is the default. With no surround track, the stereo
    track is kept as the default and a 2-channel AC-3 copy is dropped.
Subtitles
  * Only the wanted language. Best format wins: PGS, then SRT/ASS, then VobSub.
  * Never default; the forced flag is kept from the source.
Other
  * Chapters kept; global and track tags removed.
"""

import copy
import json
import shutil
from pathlib import Path

from . import tools

SUB_RANK = {"sup": 0, "srt": 1, "ass": 1, "idx": 2}
_SURROUND_CODECS = ("ac-3", "ac3", "e-ac-3", "eac3", "dts", "truehd", "flac", "pcm")


def _lang_ok(lang, wanted):
    from .joincut import _norm_lang
    return not wanted or _norm_lang(lang) in {_norm_lang(w) for w in wanted}


def channel_name(ch):
    return {1: "Mono", 2: "Stereo", 6: "Surround 5.1", 7: "Surround 6.1",
            8: "Surround 7.1"}.get(ch, f"Surround {ch}ch" if ch and ch > 2 else "Stereo")


def spec_from_track(t):
    from .subtitles import kind_of
    spec = {
        "id": t.id, "type": t.type, "codec": t.codec, "codec_id": getattr(t, "codec_id", ""),
        "language": t.language or "und", "name": t.name or "", "channels": t.channels,
        "keep": True, "default": bool(t.default), "forced": bool(t.forced),
        "props": "",
    }
    if t.type == "video" and t.width:
        spec["props"] = f"{t.width}x{t.height}"
    elif t.type == "audio":
        spec["props"] = f"{t.channels} channels" if t.channels else ""
    elif t.type == "subtitles":
        spec["sub_kind"] = kind_of(t) or ""
    return spec


def _is_commentary(spec):
    return "comment" in (spec.get("name") or "").lower()


def default_plan(track_list, languages=("eng",), subtitle_languages=None):
    specs = [spec_from_track(t) for t in track_list]
    sub_langs = languages if subtitle_languages is None else subtitle_languages

    # ---- video
    first_video = True
    for s in specs:
        if s["type"] == "video":
            s["keep"], s["default"], s["forced"] = first_video, first_video, False
            first_video = False

    # ---- audio
    audio = [s for s in specs if s["type"] == "audio"]
    wanted = [s for s in audio if _lang_ok(s["language"], languages) and not _is_commentary(s)]
    if not wanted:
        wanted = [s for s in audio if not _is_commentary(s)] or audio
    surround = next((s for s in wanted if (s["channels"] or 0) > 2), None)
    stereo = None
    if surround:
        after = [s for s in wanted if s is not surround and (s["channels"] or 0) <= 2]
        stereo = next((s for s in after if "aac" in s["codec"].lower()), None) or (after[0] if after else None)
    else:
        two = [s for s in wanted if (s["channels"] or 0) <= 2]
        stereo = next((s for s in two if "aac" in s["codec"].lower()), None) or (two[0] if two else None)
    if not surround and not stereo and wanted:
        stereo = wanted[0]

    for s in audio:
        s["keep"] = s is surround or s is stereo
        s["default"] = False
        s["forced"] = False
    if surround:
        surround["name"] = channel_name(surround["channels"])
        surround["default"] = True
    if stereo:
        stereo["name"] = channel_name(stereo["channels"] or 2) if (stereo["channels"] or 2) <= 2 \
            else channel_name(stereo["channels"])
        if not surround:
            stereo["default"] = True

    # ---- subtitles
    subs = [s for s in specs if s["type"] == "subtitles"]
    lang_subs = [s for s in subs if _lang_ok(s["language"], sub_langs)]
    best = min((SUB_RANK.get(s.get("sub_kind"), 9) for s in lang_subs), default=None)
    for s in subs:
        s["keep"] = s in lang_subs and SUB_RANK.get(s.get("sub_kind"), 9) == best
        s["default"] = False

    return {"tracks": specs, "chapters": True, "tags": False}


# ----------------------------------------------------------------------
# Reusing a plan on files with the same layout (e.g. every episode of a disc)
# ----------------------------------------------------------------------

def layout_signature(plan_or_tracks):
    tracks = plan_or_tracks["tracks"] if isinstance(plan_or_tracks, dict) else \
        [spec_from_track(t) for t in plan_or_tracks]
    return [(t["type"], (t["codec"] or "").lower(), t["language"], t["channels"]) for t in tracks]


def adapt_plan(plan, track_list):
    """Copy the user's choices onto another file. Returns None if the layout differs."""
    target = [spec_from_track(t) for t in track_list]
    if layout_signature(plan) != layout_signature({"tracks": target}):
        return None
    new = copy.deepcopy(plan)
    for spec, t in zip(new["tracks"], target):
        spec["id"] = t["id"]
    return new


def match_plan(plan, track_list):
    """Carry the user's choices onto a file whose layout differs (e.g. disc 2 of a raw re-rip).

    Every track the plan keeps is paired with the closest unused track of the same type in the target
    (language, channels, codec, name, commentary-ness); tracks that nobody paired with are not kept.
    Returns (plan_for_target, notes)."""
    from .joincut import _norm_lang
    target = [spec_from_track(t) for t in track_list]
    used, notes = set(), []
    new = {"tracks": target, "chapters": plan.get("chapters", True), "tags": plan.get("tags", False)}
    for s_ in target:
        s_["keep"] = False
    for want in [t for t in plan["tracks"] if t["keep"]]:
        best, best_score = None, -1
        for c in target:
            if c["type"] != want["type"] or c["id"] in used:
                continue
            score = 0
            score += 4 if _norm_lang(c["language"]) == _norm_lang(want["language"]) else 0
            score += 3 if c["channels"] == want["channels"] else 0
            score += 3 if want["type"] == "subtitles" and c.get("sub_kind") == want.get("sub_kind") else 0
            score += 2 if (c["codec"] or "").lower() == (want["codec"] or "").lower() else 0
            score += 2 if _is_commentary(c) == _is_commentary(want) else 0
            score += 1 if c["name"] == want["name"] else 0
            if score > best_score:
                best, best_score = c, score
        if best is None:
            notes.append(f"no {want['type']} track like {want['language']} {want['codec']} to match")
            continue
        used.add(best["id"])
        best["keep"] = True
        for k in ("default", "forced", "name"):
            best[k] = want[k]
        if (best["channels"] != want["channels"] or _norm_lang(best["language"]) != _norm_lang(want["language"])) \
                and want["type"] == "audio":
            notes.append(f"matched {want['codec']} {want['channels']}ch {want['language']} to "
                         f"{best['codec']} {best['channels']}ch {best['language']}")
    return new, notes


def kept(plan, kind=None):
    return [t for t in plan["tracks"] if t["keep"] and (kind is None or t["type"] == kind)]


def summary(plan):
    parts = []
    for t in kept(plan):
        label = t["name"] or t["codec"]
        flag = "*" if t["default"] else ""
        parts.append(f"{t['type'][0].upper()}:{label}{flag}")
    return ", ".join(parts)


# ----------------------------------------------------------------------
# mkvmerge arguments for one input file
# ----------------------------------------------------------------------

def _yn(v):
    return "yes" if v else "no"


def mkvmerge_input_args(plan, all_ids_by_type, with_properties=True):
    """Selection + per-track properties for one input. all_ids_by_type maps
    'video'/'audio'/'subtitles' -> list of every track ID of that type in the file."""
    args = []
    for kind, sel, none in (("video", "--video-tracks", "--no-video"),
                            ("audio", "--audio-tracks", "--no-audio"),
                            ("subtitles", "--subtitle-tracks", "--no-subtitles")):
        ids = [t["id"] for t in kept(plan, kind)]
        every = all_ids_by_type.get(kind, [])
        if not every:
            continue
        if not ids:
            args.append(none)
        elif sorted(ids) != sorted(every):
            args += [sel, ",".join(str(i) for i in ids)]
    if not plan.get("tags", False):
        args += ["--no-global-tags", "--no-track-tags"]
    if not plan.get("chapters", True):
        args.append("--no-chapters")
    if with_properties:
        for t in kept(plan):
            tid = t["id"]
            args += ["--language", f"{tid}:{t['language'] or 'und'}",
                     "--track-name", f"{tid}:{t['name'] or ''}",
                     "--default-track-flag", f"{tid}:{_yn(t['default'])}",
                     "--forced-display-flag", f"{tid}:{_yn(t['forced'])}"]
    return args


def ids_by_type(track_list):
    out = {}
    for t in track_list:
        out.setdefault(t.type, []).append(t.id)
    return out


# ----------------------------------------------------------------------
# Lossless remux of one file with a plan (TV episodes, already-encoded movies)
# ----------------------------------------------------------------------

def remux(src, plan, dest, title=None, track_list=None, progress=None):
    """Write `dest` from `src`, keeping/renaming tracks as planned."""
    from . import probe
    src, dest = Path(src), Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".partial")
    if track_list is None:
        track_list, _ = probe.tracks(src)

    mkvmerge = tools.find("mkvmerge")
    if mkvmerge:
        args = [mkvmerge, "--gui-mode", "-o", str(tmp)]
        args += ["--title", title or ""]
        args += mkvmerge_input_args(plan, ids_by_type(track_list))
        order = ",".join(f"0:{t['id']}" for t in kept(plan))
        args += [str(src), "--track-order", order]
        rc = tools.run_streaming(args, on_line=_mkvmerge_progress(progress))
        if rc >= 2:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"mkvmerge failed on {src.name} (exit {rc})")
    else:
        _remux_ffmpeg(src, plan, tmp, title, track_list)

    tmp.replace(dest)
    return dest


def _mkvmerge_progress(progress):
    def on_line(line):
        if progress and line.startswith("#GUI#progress"):
            try:
                progress(float(line.split()[-1].rstrip("%")) / 100)
            except ValueError:
                pass
    return on_line


def _remux_ffmpeg(src, plan, tmp, title, track_list):
    ffmpeg = tools.require("ffmpeg")
    pos = {}
    for t in track_list:
        pos.setdefault(t.type, []).append(t.id)
    letter = {"video": "v", "audio": "a", "subtitles": "s"}
    args = [ffmpeg, "-v", "error", "-y", "-i", str(src)]
    counters = {}
    meta = []
    for t in kept(plan):
        k = letter[t["type"]]
        args += ["-map", f"0:{k}:{pos[t['type']].index(t['id'])}"]
        n = counters.get(k, 0)
        counters[k] = n + 1
        meta += [f"-metadata:s:{k}:{n}", f"language={t['language'] or 'und'}",
                 f"-metadata:s:{k}:{n}", f"title={t['name'] or ''}"]
        disp = [d for d, on in (("default", t["default"]), ("forced", t["forced"])) if on]
        meta += [f"-disposition:{k}:{n}", "+".join(disp) or "0"]
    args += ["-map_metadata", "-1", "-map_chapters", "0" if plan.get("chapters", True) else "-1",
             "-c", "copy", "-metadata", f"title={title or ''}", *meta, "-f", "matroska", str(tmp)]
    tools.run(args)


def dumps(plan):
    return json.dumps(plan, indent=2)
