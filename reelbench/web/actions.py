"""What the web UI's buttons actually do. Kept separate from HTTP plumbing."""

import shutil
import time
from functools import lru_cache
from pathlib import Path

from .. import crop as crop_mod, episodes as ep_mod, joincut, probe, profile as profile_mod
from .. import aspect, metadata, render, tmdb, tracks
from ..timecode import fmt
from ..timeline import Range

MEDIA_EXT = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".mpg", ".mpeg", ".wmv"}


class Forbidden(Exception):
    pass


class App:
    def __init__(self, store, jobs, lookup, tmdb_fetch=None, meta_fetch=None):
        self._bars_cache = {}
        self.store = store
        self.jobs = jobs
        self.lookup = lookup
        self.tmdb_fetch = tmdb_fetch
        self.meta_fetch = meta_fetch
        # TMDB data may be cached for a limited time only
        store.purge_cache(tmdb.CACHE_PREFIX, tmdb.CACHE_DAYS)

    # ------------------------------------------------------------------
    # Settings (API keys are write-only: they are never sent back)
    # ------------------------------------------------------------------
    SECRETS = ("tmdb_key", "omdb_key", "server_key")

    def public_settings(self):
        s = self.store.settings()
        for k in self.SECRETS:
            s[k + "_set"] = bool(s[k])
            s[k] = ""
        return s

    def save_settings(self, body):
        body = dict(body)
        for k in self.SECRETS:
            if body.pop(k + "_clear", False):
                body[k] = ""
                if k == "tmdb_key":
                    self.store.purge_cache(tmdb.CACHE_PREFIX)
            elif not (body.get(k) or "").strip():
                body.pop(k, None)               # blank box = keep the saved key
        self.store.save_settings(body)
        return self.public_settings()

    # ------------------------------------------------------------------
    # Name lookup: your server, TMDB or OMDb; typing a name always works too
    # ------------------------------------------------------------------
    def hub(self):
        return metadata.Hub(self.store.settings(), cache=self.store,
                            fetch=self.meta_fetch, tmdb_fetch=self.tmdb_fetch)

    def movie_search(self, title, year=None, source=None):
        return self.hub().search_movie(title, year, source or None)

    def metadata_test(self, source):
        return self.hub().test(source)

    def tmdb_clear(self):
        self.store.purge_cache(tmdb.CACHE_PREFIX)
        return {"ok": True}

    # ------------------------------------------------------------------
    # Shows typed in by hand: ids are negative and episodes are generated
    # from "episodes per season", with no titles
    # ------------------------------------------------------------------
    def tv_manual(self, name, year, seasons):
        name = (name or "").strip()
        seasons = [int(n) for n in seasons if int(n) > 0]
        if not name:
            raise ValueError("Type the show's name.")
        if not seasons or len(seasons) > 60 or max(seasons) > 999:
            raise ValueError("Give the number of episodes in each season, e.g. 13, 13, 10.")
        row = self.store.add_manual_show(name, str(year or "").strip(), seasons)
        return self._manual_show(-row)

    def _manual_show(self, show_id):
        m = self.store.manual_show(-int(show_id))
        if not m:
            raise ValueError("That typed-in show no longer exists.")
        return {"id": -m["id"], "name": m["name"], "year": m["year"], "runtime": None, "image": None}

    def _manual_episodes(self, show_id):
        m = self.store.manual_show(-int(show_id))
        if not m:
            raise ValueError("That typed-in show no longer exists.")
        return [{"id": -(m["id"] * 100000 + sn * 1000 + n), "season": sn, "number": n, "name": "",
                 "runtime": None, "airdate": "", "summary": "", "image": None, "type": "regular"}
                for sn, count in enumerate(m["seasons"], start=1) for n in range(1, count + 1)]

    def _show(self, show_id):
        return self._manual_show(show_id) if int(show_id) < 0 else self.lookup.show(show_id)

    def _episodes(self, show_id):
        return self._manual_episodes(show_id) if int(show_id) < 0 else self.lookup.episodes(show_id)

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------
    def allowed_roots(self):
        s = self.store.settings()
        roots = [r for r in s["roots"] if r]
        roots += [x for x in (s["inbox"], s["tv_library"], s["movie_library"]) if x]
        return [Path(r).expanduser().resolve() for r in roots]

    def check(self, path):
        p = Path(path).expanduser().resolve()
        for root in self.allowed_roots():
            if p == root or root in p.parents:
                return p
        raise Forbidden(f"{p} is outside the folders allowed in Settings.")

    def browse(self, path=None):
        if not path:
            return {"path": None, "parent": None,
                    "dirs": [{"name": str(r), "path": str(r)} for r in self.allowed_roots()],
                    "files": []}
        p = self.check(path)
        dirs, files = [], []
        for child in sorted(p.iterdir(), key=lambda c: c.name.lower()):
            if child.name.startswith("."):
                continue
            if child.is_dir():
                dirs.append({"name": child.name, "path": str(child)})
            elif child.suffix.lower() in MEDIA_EXT:
                files.append({"name": child.name, "path": str(child),
                              "size": child.stat().st_size})
        parent = str(p.parent)
        try:
            self.check(parent)
        except Forbidden:
            parent = ""
        return {"path": str(p), "parent": parent, "dirs": dirs, "files": files}

    # ------------------------------------------------------------------
    # Probing
    # ------------------------------------------------------------------
    @lru_cache(maxsize=256)
    def _info(self, path, mtime):
        return probe.media_info(path)

    def info(self, path):
        p = self.check(path)
        if not p.exists():
            raise FileNotFoundError(f"{p.name} no longer exists. Remove it from the list.")
        return self._info(str(p), p.stat().st_mtime)

    @staticmethod
    def _encoded_hint(info):
        """Does this look like something that was already encoded (ARM/HandBrake output) rather than a raw rip?
        Raw MakeMKV rips are MPEG-2/VC-1 or very high bitrate; encoded files are lean H.264/HEVC."""
        v = next((t for t in info.tracks if t.type == "video"), None)
        if not v or not v.width or not info.duration:
            return {"looks_encoded": False, "mbps": 0}
        mbps = info.path.stat().st_size * 8 / info.duration / 1e6
        bpp = mbps * 1e6 / (v.width * v.height * 24)
        codec = (v.codec or "").lower()
        modern = any(c in codec for c in ("avc", "h.264", "h264", "hevc", "h.265", "h265", "av1", "vp9"))
        return {"looks_encoded": bool(modern and bpp < 0.22), "mbps": round(mbps, 1), "video_codec": v.codec}

    def probe(self, path):
        info = self.info(path)
        s = self.store.settings()
        plan = tracks.default_plan(info.tracks, s["audio_languages"], s["subtitle_languages"])
        return {
            "path": str(info.path), "name": info.path.name, "duration": info.duration,
            "size": info.path.stat().st_size,
            "chapters": [{"time": c.time, "title": c.title} for c in info.chapters],
            "plan": plan, "signature": tracks.layout_signature(plan),
            **self._encoded_hint(info),
            "video": next(({"width": t.width, "height": t.height,
                            "display_width": t.display_width or t.width,
                            "display_height": t.display_height or t.height}
                           for t in info.tracks if t.type == "video"), {}),
        }

    # ------------------------------------------------------------------
    # TV
    # ------------------------------------------------------------------
    # ---- watched library (Inbox)
    def library(self, path=None):
        from .. import scan
        s = self.store.settings()
        path = path or s["inbox"]
        if not path:
            return {"root": "", "groups": [], "containers": [], "sig": "", "needs_organizing": False}
        p = self.check(path)
        if str(p) != s["inbox"]:
            self.store.save_settings({"inbox": str(p)})
        return scan.scan_library(p, s["kind_overrides"], s["container_kinds"], s["rip_discs"])

    def classify(self, body):
        s = self.store.settings()
        kind = body.get("kind")
        if kind not in ("movie", "show", "mixed", "ignore", "auto"):
            raise ValueError("kind must be movie, show, mixed, ignore or auto")
        if body.get("container"):
            m = dict(s["container_kinds"]); path = str(self.check(body["container"]))
            m.pop(path, None) if kind == "auto" else m.__setitem__(path, kind)
            self.store.save_settings({"container_kinds": m})
        else:
            m = dict(s["kind_overrides"])
            for key in body.get("keys") or [body["key"]]:
                m.pop(key, None) if kind == "auto" else m.__setitem__(key, kind)
            self.store.save_settings({"kind_overrides": m})
        return self.library()

    def set_rip_disc(self, body):
        m = dict(self.store.settings()["rip_discs"])
        path = str(self.check(body["path"]))
        n = body.get("disc")
        if n in (None, "", 0):
            m.pop(path, None)
        else:
            m[path] = int(n)
        self.store.save_settings({"rip_discs": m})
        return self.library()

    def organize_preview(self):
        from .. import organize, scan
        s = self.store.settings()
        root = self.check(s["inbox"])
        groups, _ = scan.scan_library_groups(root, s["kind_overrides"], s["container_kinds"])
        return organize.plan_moves(root, groups)

    def organize_apply(self):
        from .. import organize
        plan = self.organize_preview()
        items = organize.apply_moves([{**m, "src": str(self.check(m["src"])), "dst": str(self.check(m["dst"]))}
                                      for m in plan["moves"]])
        hid = self.store.add_history(None, "organize", {"items": items})
        return {"history_id": hid, "moved": sum(1 for i in items if i["ok"]),
                "failed": [i for i in items if not i["ok"]], "skipped": plan["skipped"]}

    def media_summary(self, path):
        info = self.info(path)
        v = next((t for t in info.tracks if t.type == "video"), None)
        aud = [t for t in info.tracks if t.type == "audio"]
        sub = [t for t in info.tracks if t.type == "subtitles"]
        langs = lambda ts: ", ".join(sorted({t.language for t in ts})) or "-"
        return {"path": str(info.path), "duration": info.duration, "size": info.path.stat().st_size,
                "resolution": f"{v.width}x{v.height}" if v else "", "video": v.codec if v else "",
                "audio": [f"{t.codec} {t.channels}ch {t.language}" + (f' "{t.name}"' if t.name else "") for t in aud],
                "subtitles": [f"{t.codec} {t.language}" + (" forced" if t.forced else "") for t in sub],
                "audio_langs": langs(aud), "subtitle_langs": langs(sub),
                "chapters": len(info.chapters)}

    def scan(self, path):
        from .. import scan
        p = self.check(path)
        self.store.save_settings({"inbox": str(p)})
        return {"path": str(p), "groups": [g.to_dict() for g in scan.scan_root(p)]}

    def tv_files(self, paths):
        out = []
        for p in paths:
            pp = self.check(p)
            if pp.is_dir():
                kids = sorted((c for c in pp.iterdir() if c.suffix.lower() in MEDIA_EXT),
                              key=lambda c: _natural(c.name))
                out += [self.probe(str(c)) for c in kids]
            else:
                out.append(self.probe(str(pp)))
        return out

    def tv_exists(self, paths):
        """Which of these files have disappeared (deleted or moved while you were working)?"""
        return {"missing": [p for p in paths if not Path(p).exists()]}

    def tv_episodes(self, show_id):
        show = self._show(show_id)
        eps = self._episodes(show_id)
        used = self.store.used_episodes(int(show_id))
        return {"show": show, "episodes": eps, "used": {str(k): v for k, v in used.items()}}

    def tv_suggest(self, files, show_id, start_id=None):
        eps = self._episodes(show_id)
        used = self.store.used_episodes(int(show_id))
        files = [{"path": f["path"], "duration": f["duration"]} for f in files if Path(f["path"]).exists()]
        return ep_mod.suggest(files, eps, used_ids=set(used), start_id=start_id)

    def tv_preview(self, data):
        s = self.store.settings()
        show = data["show"]
        eps = {e["id"]: e for e in self._episodes(show["id"])}
        assignments = data.get("assignments", {})
        problems = ep_mod.validate(assignments, list(eps.values()))
        used = self.store.used_episodes(int(show["id"]))
        rows = []
        lib = Path(s["tv_library"]).expanduser() if s["tv_library"] else None
        for f in data["files"]:
            a = assignments.get(f["path"], {})
            ids = [i for i in a.get("episodes", []) if i in eps]
            gone = not Path(f["path"]).exists()
            if gone:
                ids = []
            row = {"path": f["path"], "name": Path(f["path"]).name, "skip": not ids, "missing": gone}
            if ids:
                chosen = [eps[i] for i in ids]
                rel = ep_mod.episode_relpath(show["name"], show.get("year"), chosen)
                row["rel"] = rel
                row["title"] = ep_mod.episode_title(chosen)
                row["dest"] = str(lib / rel) if lib else None
                row["exists"] = bool(lib and (lib / rel).exists())
                row["already_done"] = [i for i in ids if i in used]
            plan = (data.get("plans") or {}).get(f["path"])
            row["tracks"] = tracks.summary(plan) if plan else ""
            rows.append(row)
        if not lib:
            problems.insert(0, {"path": "", "msg": "Set the TV library folder in Settings first."})
        dests = [r["rel"] for r in rows if r.get("rel")]
        for d in {d for d in dests if dests.count(d) > 1}:
            problems.append({"path": "", "msg": f"Two files would both become {d}"})
        return {"rows": rows, "problems": problems}

    def tv_apply(self, data, overwrite=False):
        preview = self.tv_preview(data)
        blocking = [p for p in preview["problems"]]
        if blocking:
            raise ValueError("; ".join(p["msg"] for p in blocking))
        s = self.store.settings()
        show = data["show"]
        plans = data.get("plans") or {}
        todo = [r for r in preview["rows"] if not r["skip"]]
        assignments = data["assignments"]
        project_id = data.get("project_id")

        def run(job):
            items = []
            for n, row in enumerate(todo):
                if job.cancel_event.is_set():
                    break
                src, dest = Path(row["path"]), Path(row["dest"])
                item = {"src": str(src), "dest": str(dest), "episodes": assignments[row["path"]]["episodes"],
                        "ok": False}
                job.set(n / len(todo), f"{n + 1}/{len(todo)}: {dest.name}")
                job.log(f"{src.name} -> {row['rel']}")
                try:
                    if dest.exists() and not overwrite:
                        raise FileExistsError(f"{dest} already exists")
                    info = probe.media_info(src)
                    plan = plans.get(row["path"]) or tracks.default_plan(
                        info.tracks, s["audio_languages"], s["subtitle_languages"])
                    job.log(f"  source {fmt(info.duration)}, {src.stat().st_size / 1e9:.2f} GB; keeping: "
                            + tracks.summary(plan).replace("\n", "; "))
                    t0 = time.time()
                    tracks.remux(src, plan, dest, title=row["title"], track_list=info.tracks,
                                 progress=lambda f: job.set((n + f) / len(todo)))
                    job.log(f"  written in {time.time() - t0:.0f}s, {dest.stat().st_size / 1e9:.2f} GB")
                    item["ok"] = True
                    if s["after_success"] == "move":
                        done_dir = src.parent / "_processed"
                        done_dir.mkdir(exist_ok=True)
                        moved = done_dir / src.name
                        shutil.move(str(src), str(moved))
                        item["moved_to"] = str(moved)
                except Exception as e:  # noqa: BLE001
                    item["error"] = str(e)
                    job.log(f"  ERROR: {e}")
                items.append(item)
            hid = self.store.add_history(project_id, "tv", {"show": show, "items": items},
                                         show_id=int(show["id"]))
            ok = sum(1 for i in items if i["ok"])
            job.log(f"Finished: {ok} of {len(todo)} episodes written.")
            return {"history_id": hid, "ok": ok, "failed": len(items) - ok}

        return self.jobs.submit(f"TV: {show['name']} ({len(todo)} episodes)", run)

    def undo(self, history_id):
        h = self.store.history_entry(history_id)
        if not h or h["undone"]:
            raise ValueError("Nothing to undo.")
        if h["kind"] == "organize":
            from .. import organize
            log = organize.undo_moves(h["data"].get("items", []))
            self.store.mark_undone(history_id)
            return log
        log = []
        for item in h["data"].get("items", []):
            if not item.get("ok"):
                continue
            dest = Path(item["dest"])
            if dest.exists():
                dest.unlink()
                log.append(f"Removed {dest.name}")
                for folder in (dest.parent, dest.parent.parent):
                    try:
                        folder.rmdir()  # only if empty
                    except OSError:
                        break
            if item.get("moved_to") and Path(item["moved_to"]).exists():
                shutil.move(item["moved_to"], item["src"])
                log.append(f"Restored {Path(item['src']).name}")
        self.store.mark_undone(history_id)
        return log

    # ------------------------------------------------------------------
    # Movies
    # ------------------------------------------------------------------
    @lru_cache(maxsize=64)
    def _crop(self, path, mtime, w, h):
        info = probe.media_info(path)
        return crop_mod.detect(info.path, info.duration, w, h)

    def movie_output(self, data):
        if data.get("output"):
            return Path(data["output"])
        name = ep_mod.clean_name(data.get("title") or Path(data["inputs"][0]).stem)
        if data.get("year"):
            name += f" ({data['year']})"
        s = self.store.settings()
        lib = Path(s["movie_library"]).expanduser() if s["movie_library"] else \
            Path(data["inputs"][0]).parent.parent
        return lib / name / f"{name}.mkv"

    def _movie_job(self, data):
        inputs = [self.check(p) for p in data["inputs"]]
        out = self.movie_output(data)
        job = joincut.Job(inputs=inputs, output=out)
        job.removes = [(None, float(c["start"]), float(c["end"])) for c in data.get("cuts", [])
                       if float(c["end"]) > float(c["start"])]
        job.title = out.stem
        job.aspect = (data.get("aspect") or "").strip() or None
        aspect.parse(job.aspect)                    # reject nonsense early
        job.aspect_square = bool(data.get("aspect_square"))
        return job

    def _profile(self, data, first_info):
        s = self.store.settings()
        preset = data.get("preset")
        if not preset:
            v = next((t for t in first_info.tracks if t.type == "video"), None)
            preset = s["preset_hd"] if v and v.height >= 720 else s["preset_sd"]
        prof = profile_mod.from_handbrake(preset)
        if data.get("speed"):
            prof.speed = data["speed"]
        prof.audio_languages = s["audio_languages"]
        prof.subtitle_languages = s["subtitle_languages"]
        return prof, preset

    def _crop_arg(self, data, prof, info):
        mode = data.get("crop") or "preset"
        if mode == "preset":
            mode = prof.crop_mode
        if mode == "auto":
            v = next(t for t in info.tracks if t.type == "video")
            w, h = v.width, v.height
            if not (w and h):
                vv = next(t for t in probe._tracks_ffprobe(info.path) if t.type == "video")
                w, h = vv.width, vv.height
            box = self._crop(str(info.path), info.path.stat().st_mtime, w, h)
            if not box:
                return "none"
            cw, ch, x, y = box
            return f"{y}:{h - ch - y}:{x}:{w - cw - x}"
        if mode == "custom":
            return "custom"
        return mode

    def bars(self, path):
        """Are there black bars baked into the picture (letterbox, or a 4:3 picture inside a 16:9 frame)?"""
        info = self.info(path)
        v = next((t for t in info.tracks if t.type == "video"), None)
        if not v or not v.width:
            return {"bars": False}
        key = (str(info.path), info.path.stat().st_mtime)
        if key in self._bars_cache:
            return self._bars_cache[key]
        box = crop_mod.detect(info.path, info.duration, v.width, v.height)
        res = {"bars": False, "width": v.width, "height": v.height}
        if box:
            w, h, x, y = box
            lost = 1 - (w * h) / (v.width * v.height)
            res.update({"crop": [w, h, x, y], "lost_pct": round(lost * 100),
                        "top": y, "bottom": v.height - h - y, "left": x, "right": v.width - w - x,
                        "bars": lost >= 0.04,
                        "picture_shape": round(w / h, 2)})
        self._bars_cache[key] = res
        return res

    def movie_plan(self, data):
        job = self._movie_job(data)
        first = self.info(str(job.inputs[0]))
        mode = data.get("mode", "render")
        if mode == "render":
            prof, preset = self._profile(data, first)
            job.track_plan = data.get("track_plan") or render.default_source_plan(first, prof)
            crop_arg = self._crop_arg(data, prof, first)
            rp = render.build(job, prof, crop_arg=crop_arg, log=lambda *_: None,
                              audio_outputs=data.get("audio_outputs"))
            base = rp.base
            all_outputs = data.get("audio_outputs") or render.default_audio_outputs(
                [t for t in first.tracks if t.type == "audio"
                 and any(s["id"] == t.id and s["keep"] for s in job.track_plan["tracks"])], prof)
            text = render.describe(rp)
            extra = {"preset": preset, "profile": prof.describe(), "crop": rp.crop,
                     "crop_arg": crop_arg, "audio_outputs": all_outputs,
                     "source_size": rp.source_size}
        else:
            s = self.store.settings()
            job.track_plan = data.get("track_plan") or tracks.default_plan(
                first.tracks, s["audio_languages"], s["subtitle_languages"])
            base = joincut.build_plan(job)
            text = joincut.describe(base)
            extra = {}
        return {
            "text": text, "output": str(job.output),
            "exists": job.output.exists(),
            "joined": {"offsets": base.joined.offsets, "durations": base.joined.durations,
                       "total": base.joined.total},
            "out_duration": base.out_duration,
            "keeps": [[r.start, r.end] for r in base.keeps],
            "removes": [[r.start, r.end] for r in base.removes],
            "chapters_in": [{"time": c.time, "title": c.title} for c in base.chapters_in],
            "chapters_out": [{"time": c.time, "title": c.title, "moved": c.moved,
                              "from": c.origin} for c in base.chapters_out],
            "track_plan": job.track_plan,
            "warnings": base.warnings,
            "mode": mode,
            **extra,
        }

    def movie_run(self, data, overwrite=False):
        job = self._movie_job(data)
        first = self.info(str(job.inputs[0]))
        mode = data.get("mode", "render")
        if job.output.exists() and not overwrite:
            raise FileExistsError(f"{job.output} already exists.")

        if mode == "render":
            prof, _ = self._profile(data, first)
            job.track_plan = data.get("track_plan") or render.default_source_plan(first, prof)
            crop_arg = self._crop_arg(data, prof, first)
            rp = render.build(job, prof, crop_arg=crop_arg, log=lambda *_: None,
                              audio_outputs=data.get("audio_outputs"))

            def run(j):
                j.log(render.describe(rp))
                render.execute(rp, overwrite=overwrite, log=j.log,
                               progress=lambda f, st: j.set(f, st), cancel=j.cancel_event)
                return {"output": str(job.output)}
        else:
            s = self.store.settings()
            job.track_plan = data.get("track_plan") or tracks.default_plan(
                first.tracks, s["audio_languages"], s["subtitle_languages"])
            plan = joincut.build_plan(job)

            def run(j):
                j.log(joincut.describe(plan))
                j.set(None, "mkvmerge")
                joincut.execute(plan, overwrite=overwrite, log=j.log)
                return {"output": str(job.output)}

        return self.jobs.submit(f"Movie: {job.output.stem} ({mode})", run)


def _natural(name):
    import re
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", name)]


def summarize_cuts(removes):
    return ", ".join(f"{fmt(a)}-{fmt(b)}" for a, b in removes)


__all__ = ["App", "Forbidden", "Range"]
