"""Frame-accurate cut + encode in one pass.

Unlike `joincut` (which copies and so can only cut on keyframes), `render`
decodes the original rips, so every cut lands exactly where you put it.
It replaces the Avidemux -> re-rip -> HandBrake routine:

1. Plan the cuts (same inputs as joincut: --remove / --keep / Avidemux project / job file).
2. Extract each disc's subtitle tracks and re-time them to the output timeline.
3. ffmpeg decodes all discs, trims the kept pieces, joins them, deinterlaces,
   crops and encodes video + audio with the settings from your HandBrake preset.
4. mkvmerge puts video, audio, re-timed subtitles and re-mapped chapters
   together into the final MKV (ffmpeg is used if MKVToolNix isn't installed).
"""

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import aspect as aspect_mod, chapters as chapter_io, crop as crop_mod, joincut, probe, profile as profile_mod
from . import subtitles, tools
from .timecode import fmt
from .timeline import EPS

# Pieces shorter than this are skipped (half a frame at 24 fps).
_MIN_PIECE = 0.02


@dataclass
class RenderPlan:
    base: joincut.Plan
    profile: profile_mod.Profile
    pieces: list
    dmaps: list
    crop: tuple = None              # (w, h, x, y) or None
    source_size: tuple = (0, 0)
    sub_kinds: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    audio_outputs: list = field(default_factory=list)  # editable, see default_audio_outputs
    aspect: object = None           # Fraction: shape of the final picture, or None to keep the source's
    square: bool = False            # resize to square pixels instead of only flagging

    def final_size(self):
        return (self.crop[0], self.crop[1]) if self.crop else tuple(self.source_size)


def default_audio_outputs(source_audio, prof):
    """One output per (kept source audio track x preset audio entry), named and
    flagged by the house rules. A surround entry is skipped for a stereo source
    (it would just duplicate the stereo track)."""
    from .tracks import channel_name
    outs = []
    for src in source_audio:
        sch = src.channels or 2
        entries = list(prof.audio)
        has_stereo_entry = any(0 < a.max_channels <= 2 for a in entries)
        for a in entries:
            ch = min(sch, a.max_channels) if a.max_channels else sch
            if a.encoder == "ac3":
                ch = min(ch, 6)
            if a.max_channels > 2 and sch <= 2 and has_stereo_entry:
                continue
            outs.append({"source": src.id, "encoder": a.encoder, "bitrate": a.bitrate,
                         "channels": ch, "name": channel_name(ch),
                         "language": src.language or "und", "default": False, "keep": True})
    if outs:
        first_surround = next((o for o in outs if o["channels"] > 2), None)
        (first_surround or outs[0])["default"] = True
    return outs


def pieces_from_keeps(keeps, joined):
    """Split kept ranges at disc boundaries -> list of subtitles.Piece."""
    pieces, out_t = [], 0.0
    for r in keeps:
        t = r.start
        while t < r.end - EPS:
            disc, local = joined.locate(t)
            disc_end = joined.offsets[disc] + joined.durations[disc]
            end = min(r.end, disc_end)
            if end - t >= _MIN_PIECE:
                pieces.append(subtitles.Piece(disc, local, end - joined.offsets[disc], out_t))
                out_t += end - t
            t = end
    return pieces


def _parse_crop_arg(text, w, h):
    parts = [int(x) for x in text.split(":")]
    if len(parts) != 4:
        raise ValueError("--crop must be auto, none, or TOP:BOTTOM:LEFT:RIGHT")
    return crop_mod.from_tblr(*parts, w, h)


def default_source_plan(info, prof):
    """House rules for a raw rip that will be encoded: keep the main English
    (non-commentary) audio track as the source for the encoded outputs, best
    English subtitle format, chapters, no tags."""
    from . import tracks as tracks_mod
    plan = tracks_mod.default_plan(info.tracks, prof.audio_languages or ("eng",),
                                   prof.subtitle_languages or None)
    audio = [t for t in plan["tracks"] if t["type"] == "audio"]
    wanted = [t for t in audio if tracks_mod._lang_ok(t["language"], prof.audio_languages)
              and not tracks_mod._is_commentary(t)] or audio
    main = max(wanted, key=lambda t: t["channels"] or 0) if wanted else None
    if wanted:
        main = next(t for t in wanted if (t["channels"] or 0) == (main["channels"] or 0))
    for t in audio:
        t["keep"] = t is main
        t["default"] = False
    return plan


def build(job, prof, crop_arg=None, log=print, audio_outputs=None):
    job.snap = "frame"  # cut exactly at the start of a real frame
    job.loose_audio = True   # we re-encode the audio, so discs may carry different source codecs
    if not job.tracks.languages and prof.audio_languages:
        job.tracks.languages = list(prof.audio_languages)
    if job.tracks.subtitle_languages is None and prof.subtitle_languages:
        job.tracks.subtitle_languages = list(prof.subtitle_languages)

    base = joincut.build_plan(job)
    base.warnings = [w for w in base.warnings if "track IDs come from ffprobe" not in w]

    pieces = pieces_from_keeps(base.keeps, base.joined)
    dmaps = [subtitles.DiscMap([p for p in pieces if p.disc == d]) for d in range(len(base.infos))]
    rp = RenderPlan(base, prof, pieces, dmaps)
    rp.aspect = aspect_mod.parse(job.aspect)
    rp.square = bool(job.aspect_square) and rp.aspect is not None

    # --- picture size ---------------------------------------------------
    sizes = set()
    for info in base.infos:
        v = next((t for t in info.tracks if t.type == "video"), None)
        if not v:
            raise ValueError(f"{info.path.name} has no video track.")
        w, h = v.width, v.height
        if not (w and h):
            s = probe._tracks_ffprobe(info.path)
            vv = next(t for t in s if t.type == "video")
            w, h = vv.width, vv.height
        sizes.add((w, h))
    if len(sizes) > 1:
        raise ValueError(f"The discs have different picture sizes {sorted(sizes)}; can't join them.")
    rp.source_size = sizes.pop()
    W, H = rp.source_size

    # --- crop -------------------------------------------------------------
    mode = crop_arg or prof.crop_mode
    if mode == "auto":
        log("Detecting black bars...")
        boxes = [crop_mod.detect(i.path, i.duration, W, H) for i in base.infos]
        boxes = [b for b in boxes if b]
        if boxes:
            x0 = min(b[2] for b in boxes); y0 = min(b[3] for b in boxes)
            x1 = max(b[2] + b[0] for b in boxes); y1 = max(b[3] + b[1] for b in boxes)
            rp.crop = (x1 - x0 - (x1 - x0) % 2, y1 - y0 - (y1 - y0) % 2, x0, y0)
    elif mode == "custom":
        rp.crop = crop_mod.from_tblr(*prof.crop, W, H)
    elif mode not in ("none", None):
        rp.crop = _parse_crop_arg(mode, W, H)

    # --- subtitles -------------------------------------------------------
    for j, t in enumerate(base.kept_tracks[0]):
        if t.type == "subtitles":
            kind = subtitles.kind_of(t)
            if not kind:
                raise ValueError(f"Subtitle track {t.describe()} can't be re-timed yet; "
                                 "drop it with --drop-track.")
            rp.sub_kinds.append(kind)
    if audio_outputs is None:
        audio_outputs = default_audio_outputs(_kept(rp, 0, "audio"), prof)
    kept_ids = {t.id for t in _kept(rp, 0, "audio")}
    rp.audio_outputs = [o for o in audio_outputs if o.get("keep", True) and o["source"] in kept_ids]
    if "idx" in rp.sub_kinds:
        rp.warnings.append("DVD (VobSub) subtitles that start inside a removed part are dropped.")
    return rp


# ----------------------------------------------------------------------
# ffmpeg command
# ----------------------------------------------------------------------

def _kept(rp, disc, kind):
    return [t for t in rp.base.kept_tracks[disc] if t.type == kind]


def ffmpeg_args(rp, out_path):
    base, prof = rp.base, rp.profile
    src_audio = [t for t in _kept(rp, 0, "audio")
                 if any(o["source"] == t.id for o in rp.audio_outputs)]
    n_audio = len(src_audio)
    args = ["-hide_banner", "-v", "error", "-nostats", "-progress", "pipe:1", "-y"]
    args += ["-copyts"]
    for info in base.infos:
        args += ["-i", str(info.path)]

    graph = []
    labels_v, labels_a = {}, {}  # disc -> list of source labels per piece
    for d, info in enumerate(base.infos):
        my = [p for p in rp.pieces if p.disc == d]
        if not my:
            continue
        all_audio = [t for t in info.tracks if t.type == "audio"]
        if len(my) == 1:
            labels_v[d] = [f"[{d}:v:0]"]
        else:
            outs = "".join(f"[s{d}v{k}]" for k in range(len(my)))
            graph.append(f"[{d}:v:0]split={len(my)}{outs}")
            labels_v[d] = [f"[s{d}v{k}]" for k in range(len(my))]
        disc_audio = _kept(rp, d, "audio")
        first_ids = [t.id for t in _kept(rp, 0, "audio")]
        for j, t0 in enumerate(src_audio):
            t = disc_audio[first_ids.index(t0.id)]
            src = f"[{d}:a:{all_audio.index(t)}]"
            if len(my) == 1:
                labels_a[(d, j)] = [src]
            else:
                outs = "".join(f"[s{d}a{j}_{k}]" for k in range(len(my)))
                graph.append(f"{src}asplit={len(my)}{outs}")
                labels_a[(d, j)] = [f"[s{d}a{j}_{k}]" for k in range(len(my))]

    used = {}
    concat_in = []
    for n, p in enumerate(rp.pieces):
        k = used.get(p.disc, 0)
        used[p.disc] = k + 1
        graph.append(f"{labels_v[p.disc][k]}trim=start={p.start:.6f}:end={p.end:.6f},"
                     f"setpts=PTS-STARTPTS{',setsar=1' if rp.aspect else ''}[pv{n}]")
        concat_in.append(f"[pv{n}]")
        for j in range(n_audio):
            graph.append(f"{labels_a[(p.disc, j)][k]}atrim=start={p.start:.6f}:end={p.end:.6f},"
                         f"asetpts=PTS-STARTPTS[pa{n}_{j}]")
            concat_in.append(f"[pa{n}_{j}]")

    cat_out = "[vc]" + "".join(f"[ac{j}]" for j in range(n_audio))
    graph.append("".join(concat_in) + f"concat=n={len(rp.pieces)}:v=1:a={n_audio}{cat_out}")

    vf = []
    if prof.deinterlace:
        vf.append("bwdif=mode=send_frame:parity=auto:deint=interlaced")
    if rp.crop:
        w, h, x, y = rp.crop
        vf.append(f"crop={w}:{h}:{x}:{y}")
    if rp.aspect:
        fw, fh = rp.final_size()
        if rp.square:
            vf.append(f"scale={aspect_mod.square_size(rp.aspect, fh)[0]}:{fh}:flags=lanczos")
            vf.append("setsar=1")
        else:
            sar = aspect_mod.sar_for(rp.aspect, fw, fh)
            vf.append(f"setsar={sar.numerator}/{sar.denominator}")
    graph.append(f"[vc]{','.join(vf) or 'null'}[vout]")

    audio_maps = []  # (output, label)
    for j, src in enumerate(src_audio):
        outs = [o for o in rp.audio_outputs if o["source"] == src.id]
        if len(outs) == 1:
            audio_maps.append((outs[0], f"[ac{j}]"))
        else:
            labels = "".join(f"[ao{j}_{i}]" for i in range(len(outs)))
            graph.append(f"[ac{j}]asplit={len(outs)}{labels}")
            audio_maps += [(o, f"[ao{j}_{i}]") for i, o in enumerate(outs)]
    # keep the order the user chose
    audio_maps.sort(key=lambda m: rp.audio_outputs.index(m[0]))

    args += ["-filter_complex", ";\n".join(graph), "-map", "[vout]"]
    for _, label in audio_maps:
        args += ["-map", label]

    # video
    args += ["-c:v", prof.video_encoder, "-preset", prof.speed, "-crf", f"{prof.quality:g}"]
    if prof.tune:
        args += ["-tune", prof.tune]
    if prof.video_encoder == "libx265":
        args += ["-x265-params", "log-level=error"]
    if prof.pix_fmt:
        args += ["-pix_fmt", prof.pix_fmt]
    if prof.fps_mode == "cfr":
        args += ["-fps_mode", "cfr"]

    # audio
    for n, (o, _) in enumerate(audio_maps):
        args += [f"-c:a:{n}", o["encoder"], f"-b:a:{n}", f"{o['bitrate']}k",
                 f"-ac:a:{n}", str(o["channels"]),
                 f"-metadata:s:a:{n}", f"language={o.get('language') or 'und'}",
                 f"-metadata:s:a:{n}", f"title={o.get('name') or ''}",
                 f"-disposition:a:{n}", "default" if o.get("default") else "0"]
    vspec = next((t for t in rp.base.disc_plans[0]["tracks"] if t["type"] == "video" and t["keep"]), {})
    args += ["-metadata:s:v:0", f"language={vspec.get('language') or 'und'}",
             "-metadata:s:v:0", f"title={vspec.get('name') or ''}",
             "-disposition:v:0", "default"]

    args += ["-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn", str(out_path)]
    return [tools.require("ffmpeg")] + args


# ----------------------------------------------------------------------
# Reporting
# ----------------------------------------------------------------------

def describe(rp):
    text = joincut.describe(rp.base).replace("Join & Cut plan", "Render plan (frame-accurate)")
    lines = [text.rstrip(), ""]
    prof = rp.profile
    lines.append(f"Encode: {prof.name}")
    lines.append(f"  video: {prof.describe()}")
    W, H = rp.source_size
    if rp.crop:
        w, h, x, y = rp.crop
        lines.append(f"  crop:  {W}x{H} -> {w}x{h}  (top {y}, bottom {H - h - y}, left {x}, right {W - w - x})")
    else:
        lines.append(f"  crop:  none ({W}x{H})")
    if rp.aspect:
        how = ("resized to square pixels" if rp.square else "display flag, pixels not stretched")
        lines.append(f"  shape: shown as {aspect_mod.label(rp.aspect)} ({how})")
    for o in rp.audio_outputs:
        flag = " (default)" if o.get("default") else ""
        lines.append(f"  audio: track #{o['source']} -> {o['encoder']} {o['bitrate']}k "
                     f"{o['channels']}ch \"{o['name']}\"{flag}")
    for kind, t in zip(rp.sub_kinds, _kept(rp, 0, "subtitles")):
        lines.append(f"  subs:  track #{t.id} {t.language} ({kind}) -> re-timed")
    lines.append("")
    lines.append(f"Pieces ({len(rp.pieces)}):")
    for p in rp.pieces:
        lines.append(f"  disc {p.disc + 1}  {fmt(p.start)} - {fmt(p.end)}  ->  output {fmt(p.out)}")
    lines.append("")
    if rp.warnings:
        lines += [f"  ! {w}" for w in rp.warnings] + [""]
    return "\n".join(lines)


# ----------------------------------------------------------------------
# Execution
# ----------------------------------------------------------------------

def _sub_spec(rp, track):
    """User's subtitle settings (name/language/flags) for a source track of disc 1."""
    for t in rp.base.disc_plans[0]["tracks"]:
        if t["id"] == track.id:
            return t
    return {"language": track.language, "name": track.name, "forced": track.forced, "default": False}


def execute(rp, keep_work=False, overwrite=False, log=print, progress=None, cancel=None):
    """progress(fraction, stage) is called during the encode if given."""
    out = rp.base.job.output
    if out.exists() and not overwrite:
        raise FileExistsError(f"{out} already exists.")
    out.parent.mkdir(parents=True, exist_ok=True)

    work = out.parent / f".reelbench-work-{out.stem}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    def stage(frac, name):
        if progress:
            progress(frac, name)

    # 1. subtitles (fast, so problems show up before the long encode)
    stage(0.0, "subtitles")
    sub_tracks = []
    sub_positions = [_kept(rp, d, "subtitles") for d in range(len(rp.base.infos))]
    if sub_positions[0]:
        log("Extracting and re-timing subtitles...")
        extracted = [subtitles.extract(info, sub_positions[d], work, d + 1)
                     for d, info in enumerate(rp.base.infos)]
        for j, kind in enumerate(rp.sub_kinds):
            files = [extracted[d][sub_positions[d][j].id] for d in range(len(rp.base.infos))]
            path, count = subtitles.build_track(kind, files, rp.dmaps, work / f"out-sub{j}")
            spec = _sub_spec(rp, sub_positions[0][j])
            sub_tracks.append((path, spec))
            log(f"  subtitle track {j + 1} ({spec['language']}, {kind}): {count} subtitles")

    chapters_xml = chapter_io.write_xml(rp.base.chapters_out, work / "chapters.xml",
                                        rp.base.job.chapter_language)

    # 2. encode
    video = work / "encoded.mkv"
    log("Encoding...")
    cmd = ffmpeg_args(rp, video)
    (work / "ffmpeg-command.txt").write_text(" ".join(f'"{c}"' if " " in c or ";" in c else c
                                                      for c in cmd), encoding="utf-8")
    total = max(rp.base.out_duration, 0.001)
    errors = []
    prog = {}

    def on_line(line):
        k, _, v = line.partition("=")
        prog[k] = v
        if k in ("out_time_us", "out_time_ms"):
            try:
                stage(min(int(v) / 1e6 / total, 1.0) * 0.97, "encoding")
            except ValueError:
                pass
        elif k == "progress" and hasattr(log, "__self__") and hasattr(log.__self__, "log_every"):
            try:
                t = int(prog.get("out_time_us") or prog.get("out_time_ms") or 0) / 1e6
                size = int(prog.get("total_size") or 0) / 1e9
                log.__self__.log_every("enc", 30,
                    f"  encoded {fmt(t)} of {fmt(total)} ({t / total * 100:.0f}%) - "
                    f"{prog.get('speed', '?').strip()} speed, {prog.get('fps', '?')} fps, {size:.2f} GB so far")
            except ValueError:
                pass

    rc = tools.run_streaming(cmd, on_line=on_line, on_err=errors.append, cancel=cancel)
    if rc != 0:
        raise RuntimeError(f"ffmpeg failed (exit {rc}): {' '.join(errors[-5:])}\n"
                           f"Work files kept in {work}")

    # 3. mux
    stage(0.97, "muxing")
    log("Muxing subtitles and chapters...")
    tmp = work / "final.mkv"
    title = rp.base.job.title or out.stem
    if tools.find("mkvmerge"):
        display = (aspect_mod.display_size(rp.aspect, rp.final_size()[1])
                   if rp.aspect and not rp.square else None)
        _mux_mkvmerge(tmp, video, sub_tracks, chapters_xml if rp.base.chapters_out else None, title,
                      display=display)
    else:
        _mux_ffmpeg(tmp, video, sub_tracks, rp.base.chapters_out, title, work)

    if out.exists():
        out.unlink()
    shutil.move(str(tmp), str(out))

    actual = probe.duration(out)
    diff = actual - rp.base.out_duration
    log(f"Done: {out}")
    try:
        src_gb = sum(Path(i.path).stat().st_size for i in rp.base.infos) / 1e9
        log(f"  size {out.stat().st_size / 1e9:.2f} GB (sources {src_gb:.2f} GB)")
    except OSError:
        pass
    log(f"  expected length {fmt(rp.base.out_duration)}, got {fmt(actual)} ({diff:+.3f}s)")
    if abs(diff) > 1.0:
        log("  ! Length is off by more than a second - please spot-check it.")
    if keep_work:
        log(f"  work files kept in {work}")
    else:
        shutil.rmtree(work, ignore_errors=True)
    stage(1.0, "done")
    return out


def _mux_mkvmerge(dest, video, sub_tracks, chapters_xml, title, display=None):
    args = [tools.require("mkvmerge"), "-o", str(dest), "--title", title]
    if chapters_xml:
        args += ["--chapters", str(chapters_xml)]
    args += ["--no-global-tags", "--no-track-tags"]
    if display:
        args += ["--display-dimensions", f"0:{display[0]}x{display[1]}"]
    args += [str(video)]
    for path, spec in sub_tracks:
        args += ["--language", f"0:{spec.get('language') or 'und'}",
                 "--default-track-flag", f"0:{'yes' if spec.get('default') else 'no'}",
                 "--forced-display-flag", f"0:{'yes' if spec.get('forced') else 'no'}",
                 "--track-name", f"0:{spec.get('name') or ''}",
                 str(path)]
    r = tools.run(args, check=False)
    if r.returncode >= 2:
        raise RuntimeError(f"mkvmerge failed:\n{r.stdout}\n{r.stderr}")


def _ffmetadata(chapters, total):
    lines = [";FFMETADATA1"]
    for i, c in enumerate(chapters):
        end = chapters[i + 1].time if i + 1 < len(chapters) else total
        title = c.title.replace("=", "\\=").replace(";", "\\;").replace("#", "\\#")
        lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={round(c.time * 1000)}",
                  f"END={round(end * 1000)}", f"title={title}"]
    return "\n".join(lines) + "\n"


def _mux_ffmpeg(dest, video, sub_tracks, chapters, title, work):
    ffmpeg = tools.require("ffmpeg")
    meta = work / "chapters.ffmeta"
    meta.write_text(_ffmetadata(chapters, probe.duration(video)), encoding="utf-8")
    args = [ffmpeg, "-v", "error", "-y", "-copyts", "-i", str(video)]
    for path, _ in sub_tracks:
        args += ["-i", str(path)]
    args += ["-i", str(meta), "-map", "0"]
    for n in range(len(sub_tracks)):
        args += ["-map", f"{n + 1}:0"]
    args += ["-map_chapters", str(len(sub_tracks) + 1),
             "-metadata", f"title={title}", "-c", "copy"]
    for n, (_, spec) in enumerate(sub_tracks):
        disp = [d for d in ("default", "forced") if spec.get(d)]
        args += [f"-metadata:s:s:{n}", f"language={spec.get('language') or 'und'}",
                 f"-metadata:s:s:{n}", f"title={spec.get('name') or ''}",
                 f"-disposition:s:{n}", "+".join(disp) or "0"]
    args.append(str(dest))
    tools.run(args)
