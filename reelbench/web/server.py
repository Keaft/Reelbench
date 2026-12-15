"""Local web server for Reelbench (standard library only)."""

import json
import mimetypes
import re
import subprocess
import traceback
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .. import __version__, episodes, frames, tools
from ..jobs import JobQueue
from ..store import Store
from .actions import App, Forbidden

STATIC = Path(__file__).parent / "static"


def make_handler(app):
    routes_get, routes_post = {}, {}

    def get(path):
        def deco(fn):
            routes_get[path] = fn
            return fn
        return deco

    def post(path):
        def deco(fn):
            routes_post[path] = fn
            return fn
        return deco

    # ---------------- GET ----------------
    @get("/api/status")
    def _status(q, h):
        from .. import ffget
        return {"version": __version__, "ffmpeg_fetch": dict(ffget.status),
                "tools": {n: bool(tools.find(n)) for n in
                          ("ffmpeg", "ffprobe", "mkvmerge", "mkvextract", "mkvpropedit")}}

    @get("/api/settings")
    def _settings(q, h):
        return app.public_settings()

    @get("/api/browse")
    def _browse(q, h):
        return app.browse(q.get("path"))

    @get("/api/movie/search")
    def _movie_search(q, h):
        return app.movie_search(q.get("q", ""), q.get("year"), q.get("source"))

    @get("/api/library")
    def _library(q, h):
        return app.library(q.get("path"))

    @post("/api/library/classify")
    def _classify(b, h):
        return app.classify(b)

    @post("/api/library/disc")
    def _disc(b, h):
        return app.set_rip_disc(b)

    @get("/api/library/organize/preview")
    def _org_preview(q, h):
        return app.organize_preview()

    @post("/api/library/organize/apply")
    def _org_apply(b, h):
        return app.organize_apply()

    @get("/api/movie/bars")
    def _bars(q, h):
        return app.bars(q["path"])

    @get("/api/media/summary")
    def _summary(q, h):
        return app.media_summary(q["path"])

    @get("/api/scan")
    def _scan(q, h):
        return app.scan(q["path"])

    @get("/api/probe")
    def _probe(q, h):
        return app.probe(q["path"])

    @get("/api/frame")
    def _frame(q, h):
        p = app.check(q["path"])
        h.send_bytes(frames.frame(p, float(q["t"]), int(q.get("w", 960))), "image/jpeg", cache=True)

    @get("/api/thumb")
    def _thumb(q, h):
        p = app.check(q["path"])
        h.send_bytes(frames.thumb(p, float(q["t"]), int(q.get("w", 192))), "image/jpeg", cache=True)

    @get("/api/frames")
    def _frames(q, h):
        p = app.check(q["path"])
        return {"times": frames.frame_times(p, float(q["t"])), "info": frames.video_info(p)}

    @get("/api/clip")
    def _clip(q, h):
        p = app.check(q["path"])
        out = frames.clip(p, float(q["t"]), float(q.get("dur", 8)), q.get("audio", "0"))
        h.send_file(out, "video/mp4")

    @get("/api/tv/search")
    def _tv_search(q, h):
        return app.lookup.search(q["q"])

    @get("/api/tv/episodes")
    def _tv_eps(q, h):
        return app.tv_episodes(int(q["show"]))

    @get("/api/history")
    def _history(q, h):
        show = int(q["show"]) if q.get("show") else None
        return app.store.history(show_id=show)

    @get("/api/projects")
    def _projects(q, h):
        return app.store.projects(q.get("kind"))

    @get("/api/project")
    def _project(q, h):
        return app.store.project(int(q["id"]))

    @get("/api/jobs")
    def _jobs(q, h):
        return app.jobs.list()

    @get("/api/job")
    def _job(q, h):
        j = app.jobs.jobs.get(int(q["id"]))
        return j.to_dict(with_log=True) if j else None

    @get("/api/presets")
    def _presets(q, h):
        from ..profile import from_handbrake
        from ..store import PRESET_DIR
        out = []
        for f in sorted(PRESET_DIR.glob("*.json")):
            try:
                p = from_handbrake(f)
                out.append({"path": str(f), "name": p.name, "describe": p.describe()})
            except Exception as e:  # noqa: BLE001
                out.append({"path": str(f), "name": f.stem, "describe": f"unreadable: {e}"})
        return out

    # ---------------- POST ----------------
    @post("/api/metadata/test")
    def _meta_test(b, h):
        return app.metadata_test(b.get("source"))

    @post("/api/tv/manual")
    def _tv_manual(b, h):
        return app.tv_manual(b.get("name"), b.get("year"), b.get("seasons", []))

    @post("/api/tmdb/clear")
    def _tmdb_clear(b, h):
        return app.tmdb_clear()

    @post("/api/settings")
    def _save_settings(b, h):
        return app.save_settings(b)

    @post("/api/tv/files")
    def _tv_files(b, h):
        return app.tv_files(b["paths"])

    @post("/api/tv/exists")
    def _tv_exists(b, h):
        return app.tv_exists(b["paths"])

    @post("/api/tv/suggest")
    def _tv_suggest(b, h):
        return app.tv_suggest(b["files"], int(b["show_id"]), b.get("start_id"))

    @post("/api/tv/preview")
    def _tv_preview(b, h):
        return app.tv_preview(b)

    @post("/api/tv/apply")
    def _tv_apply(b, h):
        return app.tv_apply(b, overwrite=bool(b.get("overwrite"))).to_dict()

    @post("/api/undo")
    def _undo(b, h):
        return {"log": app.undo(int(b["id"]))}

    @post("/api/project")
    def _save_project(b, h):
        pid = app.store.save_project(b.get("id"), b["kind"], b.get("name") or "Untitled", b["data"])
        return {"id": pid}

    @post("/api/project/delete")
    def _del_project(b, h):
        app.store.delete_project(int(b["id"]))
        return {"ok": True}

    @post("/api/movie/plan")
    def _movie_plan(b, h):
        return app.movie_plan(b)

    @post("/api/movie/run")
    def _movie_run(b, h):
        return app.movie_run(b, overwrite=bool(b.get("overwrite"))).to_dict()

    @post("/api/jobs/cancel")
    def _cancel(b, h):
        j = app.jobs.cancel(int(b["id"]))
        return j.to_dict() if j else None

    class Handler(BaseHTTPRequestHandler):
        server_version = f"Reelbench/{__version__}"

        def log_message(self, fmt, *args):  # quiet
            pass

        # -- helpers
        def send_json(self, data, status=200):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_bytes(self, data, ctype, cache=False):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            if cache:
                self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(data)
            self._sent = True

        def send_file(self, path, ctype):
            size = path.stat().st_size
            rng = self.headers.get("Range")
            start, end = 0, size - 1
            m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
            if m:
                if m.group(1):
                    start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            else:
                self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                remaining = end - start + 1
                while remaining > 0:
                    chunk = f.read(min(1 << 16, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            self._sent = True

        def _dispatch(self, routes, arg):
            url = urlparse(self.path)
            fn = routes.get(url.path)
            if not fn:
                return False
            self._sent = False
            try:
                result = fn(arg, self)
                if not self._sent:
                    self.send_json(result)
            except Forbidden as e:
                self.send_json({"error": str(e)}, 403)
            except (KeyError, ValueError, FileNotFoundError, FileExistsError, RuntimeError,
                    tools.ToolMissing, subprocess.CalledProcessError) as e:
                self.send_json({"error": str(e) or e.__class__.__name__}, 400)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self.send_json({"error": f"{e.__class__.__name__}: {e}"}, 500)
            return True

        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v[-1] for k, v in parse_qs(url.query).items()}
            if self._dispatch(routes_get, q):
                return
            rel = url.path.lstrip("/") or "index.html"
            f = (STATIC / rel).resolve()
            if STATIC.resolve() not in f.parents or not f.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            data = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                self.send_json({"error": "bad JSON"}, 400)
                return
            if not self._dispatch(routes_post, body):
                self.send_error(HTTPStatus.NOT_FOUND)

    return Handler


def serve(host="127.0.0.1", port=8765, db=None, open_browser=True, lookup=None, tmdb_fetch=None, meta_fetch=None):
    store = Store(db)
    app = App(store, JobQueue(), lookup or episodes.Lookup(cache=store), tmdb_fetch, meta_fetch)
    from .. import ffget
    ffget.ensure_in_background()
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}/"
    print(f"Reelbench running at {url}  (Ctrl+C to stop)")
    if host not in ("127.0.0.1", "localhost"):
        print("  ! Listening on the network: anyone who can reach this machine can use it.")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    return app
