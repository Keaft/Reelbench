"""Command line interface: python3 reelbench.py <command> ..."""

import argparse
import sys
from pathlib import Path

from . import __version__, joincut, probe, tools
from .timecode import fmt, parse_range


def _confirm(question):
    try:
        return input(f"{question} (y/n): ").strip().lower() == "y"
    except EOFError:
        return False


# ----------------------------------------------------------------------
# probe
# ----------------------------------------------------------------------

def cmd_scan(args):
    from . import scan
    groups = scan.scan_root(args.folder)
    for g in groups:
        year = f" ({g.year})" if g.year else ""
        print(f"[{g.kind}] {g.title}{'' if g.title.endswith(')') else year}")
        for h in g.hints:
            print(f"    note: {h}")
        for fo in g.folders:
            print(f"    {fo.name}/")
            for f in fo.files:
                tag = f" {f.disc_tag}" if f.disc_tag else ""
                print(f"        {f.role:5}{tag:4} {Path(f.path).name}  {f.size / 1e9:.2f} GB"
                      + (f"   <- {f.note}" if f.note else ""))
    print(f"\n{len(groups)} titles")
    return 0


def cmd_probe(args):
    for path in args.files:
        info = probe.media_info(path)
        print(f"{info.path.name}")
        print(f"  length: {fmt(info.duration)}")
        print(f"  tracks (IDs from {info.track_id_source}):")
        for t in info.tracks:
            print(f"    {t.describe()}")
        print(f"  chapters: {len(info.chapters)}")
        for c in info.chapters:
            print(f"    {fmt(c.time)}  {c.title}")
        print()
    return 0


# ----------------------------------------------------------------------
# joincut
# ----------------------------------------------------------------------

def _build_job(args):
    if args.job:
        job = joincut.job_from_file(args.job)
        if args.output:
            job.output = Path(args.output)
        return job

    if args.avidemux:
        job = joincut.job_from_avidemux(args.avidemux, inputs=args.inputs or None, output=args.output)
    else:
        if not args.inputs:
            raise SystemExit("Give the disc files (in order), or --job / --avidemux.")
        if not args.output:
            raise SystemExit("Give an output file with -o.")
        job = joincut.Job(inputs=[Path(p) for p in args.inputs], output=Path(args.output))
        job.removes = [parse_range(r) for r in args.remove]
        job.keeps = [parse_range(r) for r in args.keep]
        if job.removes and job.keeps:
            raise SystemExit("Use either --remove or --keep, not both.")

    langs = []
    for item in args.lang:
        langs += [x.strip() for x in item.split(",") if x.strip()]
    job.tracks = joincut.TrackRules(languages=langs,
                                    drop_commentary=args.drop_commentary,
                                    drop_ids=args.drop_track)
    job.snap = not args.no_snap
    job.chapter_min_gap = args.chapter_gap
    job.chapter_renumber = args.renumber
    if args.title:
        job.title = args.title
    if args.aspect:
        from . import aspect
        aspect.parse(args.aspect)
        job.aspect = args.aspect
    if getattr(args, "square_pixels", False):
        job.aspect_square = True
    return job


def cmd_joincut(args):
    job = _build_job(args)
    plan = joincut.build_plan(job)
    print(joincut.describe(plan))

    tmp = job.output.parent / f".reelbench-work-{job.output.stem}" / "joined.mkv"
    print("mkvmerge arguments:")
    print("  " + " ".join(_quote(a) for a in joincut.mkvmerge_args(plan, tmp)))
    print()
    print(f"Output: {job.output}")
    print()

    if args.dry_run:
        print("Dry run - nothing written.")
        return 0
    if not args.yes and not _confirm("Create the movie?"):
        print("Cancelled.")
        return 1
    joincut.execute(plan, keep_work=args.keep_work, overwrite=args.overwrite)
    return 0


def cmd_render(args):
    from . import profile as profile_mod, render

    job = _build_job(args)
    extra = getattr(job, "extra", {}).get("render", {})
    preset = args.preset or extra.get("preset")
    if preset:
        p = Path(preset)
        if not p.is_absolute() and getattr(job, "base_dir", None) and not args.preset:
            p = job.base_dir / p
        prof = profile_mod.from_handbrake(p)
    else:
        prof = profile_mod.Profile()
    if args.speed:
        prof.speed = args.speed
    if args.rf is not None:
        prof.quality = args.rf
    crop = args.crop or extra.get("crop")

    rp = render.build(job, prof, crop_arg=crop)
    print(render.describe(rp))
    print(f"Output: {job.output}")
    print()
    if args.dry_run:
        print("Dry run - nothing written.")
        return 0
    if not args.yes and not _confirm("Start the encode?"):
        print("Cancelled.")
        return 1
    render.execute(rp, keep_work=args.keep_work, overwrite=args.overwrite)
    return 0


def _quote(a):
    return f'"{a}"' if (" " in a or not a) else a


# ----------------------------------------------------------------------

def _add_job_args(sp):
    sp.add_argument("inputs", nargs="*", help="Disc files in order (disc 1, disc 2, ...).")
    sp.add_argument("-o", "--output")
    sp.add_argument("--remove", action="append", default=[], metavar="RANGE",
                    help="Part to cut out (repeatable).")
    sp.add_argument("--keep", action="append", default=[], metavar="RANGE",
                    help="Part to keep (repeatable). Alternative to --remove.")
    sp.add_argument("--avidemux", metavar="PROJECT.py",
                    help="Take the cuts from an Avidemux project file.")
    sp.add_argument("--job", metavar="JOB.json", help="Read everything from a job file.")
    sp.add_argument("--lang", action="append", default=[],
                    help="Keep only audio/subtitles in these languages, e.g. --lang eng.")
    sp.add_argument("--drop-commentary", action="store_true",
                    help="Drop audio tracks whose name mentions commentary.")
    sp.add_argument("--drop-track", action="append", type=int, default=[], metavar="ID",
                    help="Drop this track ID from every disc (see 'probe').")
    sp.add_argument("--chapter-gap", type=float, default=1.0, metavar="SECONDS",
                    help="Merge chapters closer together than this (default 1.0).")
    sp.add_argument("--renumber", choices=["auto", "always", "never"], default="auto",
                    help="Renumber chapter titles (auto = only if they're generic).")
    sp.add_argument("--title", help="Title stored inside the MKV (default: output file name).")
    sp.add_argument("--aspect", metavar="SHAPE",
                    help="Fix a squished picture: the shape of the final picture, e.g. 16:9, 4:3 or 2.35. "
                         "Only the display flag changes, unless --square-pixels is used with render.")
    sp.add_argument("-n", "--dry-run", action="store_true", help="Show the plan only.")
    sp.add_argument("-y", "--yes", action="store_true", help="Don't ask for confirmation.")
    sp.add_argument("--overwrite", action="store_true")
    sp.add_argument("--keep-work", action="store_true", help="Keep the temporary work folder.")


def make_parser():
    p = argparse.ArgumentParser(
        prog="reelbench",
        description="Reelbench - the last mile between your rips and your library.",
    )
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)

    sv = sub.add_parser("serve", help="Start the web app (opens your browser).")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--host", default="127.0.0.1",
                    help="Use 0.0.0.0 to reach it from other computers on your network.")
    sv.add_argument("--no-browser", action="store_true")
    sv.set_defaults(func=lambda a: (__import__("reelbench.web.server", fromlist=["serve"])
                                    .serve(a.host, a.port, open_browser=not a.no_browser), 0)[1])

    sc = sub.add_parser("scan", help="List the movies and shows found in a rip folder tree.")
    sc.add_argument("folder", help="Folder containing Movies/ and Shows/ (or one of them).")
    sc.set_defaults(func=cmd_scan)

    gf = sub.add_parser("get-ffmpeg", help="Download a full ffmpeg (with H.265) for Reelbench to use.")
    gf.set_defaults(func=cmd_get_ffmpeg)
    pr = sub.add_parser("probe", help="Show tracks and chapters of media files.")
    pr.add_argument("files", nargs="+")
    pr.set_defaults(func=cmd_probe)

    jc = sub.add_parser(
        "joincut",
        help="Join disc files and cut parts out, keeping subtitles and chapters aligned.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
Times: SS, MM:SS or H:MM:SS(.mmm). Ranges are START-END on the joined
timeline (what you see in Avidemux after appending disc 2), or prefix with
a disc number to use that disc's own clock:  d2@0:00:00-0:01:10

Examples:
  reelbench joincut d1.mkv d2.mkv -o "Movie (1999).mkv"
  reelbench joincut d1.mkv d2.mkv -o out.mkv --remove 0-1:32 --remove d2@0-0:45
  reelbench joincut --avidemux project.py -o "Movie (1999).mkv"
  reelbench joincut --job job.json
""")
    _add_job_args(jc)
    jc.add_argument("--no-snap", action="store_true",
                    help="Don't pre-compute keyframe positions.")
    jc.set_defaults(func=cmd_joincut)

    rd = sub.add_parser(
        "render",
        help="Frame-accurate cut + join + encode (HandBrake preset), with subtitles and chapters re-timed.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
Takes the same cut options as joincut, but re-encodes, so cuts are exact to
the frame instead of snapping to keyframes. Start from the untouched MakeMKV
rips.

Examples:
  reelbench render d1.mkv d2.mkv -o "Movie (1999).mkv" --preset presets/SD_NoCrop_Slow.json \\
      --remove d1@1:48:10.2-1:52:31 --remove d2@0-1:05
  reelbench render --avidemux cuts.py -o "Movie (1999).mkv" --preset presets/HD_NoCrop_Slow.json
  reelbench render movie.mkv -o out.mkv --preset presets/SD_FakeWidescreen.json   # auto crop
""")
    _add_job_args(rd)
    rd.add_argument("--preset", metavar="HANDBRAKE.json",
                    help="HandBrake preset export to take encode settings from.")
    rd.add_argument("--crop", metavar="MODE",
                    help="auto, none, or TOP:BOTTOM:LEFT:RIGHT (overrides the preset).")
    rd.add_argument("--square-pixels", action="store_true",
                    help="With --aspect: resize to square pixels instead of only setting the display flag.")
    rd.add_argument("--speed", help="Override encoder speed preset (e.g. ultrafast for a test).")
    rd.add_argument("--rf", type=float, help="Override RF/CRF quality.")
    rd.set_defaults(func=cmd_render, no_snap=True)
    return p


def cmd_get_ffmpeg(args):
    from . import ffget
    if not ffget.needed():
        print("ffmpeg with H.265 support is already available.")
        return 0
    ok = ffget.fetch()
    print(ffget.status["message"])
    return 0 if ok else 1


def main(argv=None):
    args = make_parser().parse_args(argv)
    try:
        return args.func(args)
    except tools.ToolMissing as e:
        print(f"ERROR: {e}")
    except (ValueError, FileNotFoundError, FileExistsError, RuntimeError) as e:
        print(f"ERROR: {e}")
    except KeyboardInterrupt:
        print("\nCancelled.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
