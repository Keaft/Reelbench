"""SQLite storage: settings, saved projects, history (for undo) and a web cache."""

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

PRESET_DIR = Path(__file__).resolve().parent.parent / "presets"


def default_db_path():
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "reelbench"
    base.mkdir(parents=True, exist_ok=True)
    return base / "reelbench.db"


DEFAULT_SETTINGS = {
    "roots": [str(Path.home())],
    "inbox": "",                      # the watched folder (Movies/ and Shows/ rip folders)
    "kind_overrides": {},             # {title key: movie|show|ignore} chosen in the Inbox
    "rip_discs": {},                  # {rip folder path: disc number} typed in the Inbox
    "container_kinds": {},            # {folder path: movie|show|mixed|ignore} for oddly named folders
    "metadata_source": "auto",        # auto | server | tmdb | omdb
    "server_type": "jellyfin",        # jellyfin | emby
    "server_url": "",                 # e.g. http://192.168.1.20:8096
    "server_key": "",                 # secret: never sent back to the browser
    "tmdb_key": "",                   # secret: TMDB key or read token
    "omdb_key": "",                   # secret
    "tv_library": "",
    "movie_library": "",
    "audio_languages": ["eng"],
    "subtitle_languages": ["eng"],
    "after_success": "keep",          # keep | move  (move originals into a _processed folder)
    "preset_sd": str(PRESET_DIR / "SD_NoCrop_Slow.json"),
    "preset_hd": str(PRESET_DIR / "HD_NoCrop_Slow.json"),
    "preset_fakewide": str(PRESET_DIR / "SD_FakeWidescreen.json"),
}


class Store:
    def __init__(self, path=None):
        self.path = Path(path or default_db_path())
        self._lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        try:
            os.chmod(self.path, 0o600)          # holds API keys
        except OSError:
            pass
        self.db.row_factory = sqlite3.Row
        with self._lock:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS projects (
                    id INTEGER PRIMARY KEY, kind TEXT, name TEXT, data TEXT,
                    created REAL, updated REAL);
                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY, project_id INTEGER, kind TEXT, show_id INTEGER,
                    created REAL, data TEXT, undone INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS manual_shows (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, year TEXT, seasons TEXT);
                CREATE TABLE IF NOT EXISTS http_cache (url TEXT PRIMARY KEY, data TEXT, fetched REAL);
            """)
            self.db.commit()

    def _q(self, sql, args=(), one=False, commit=False):
        with self._lock:
            cur = self.db.execute(sql, args)
            if commit:
                self.db.commit()
                return cur.lastrowid
            rows = cur.fetchall()
        return (rows[0] if rows else None) if one else rows

    # ---- settings
    def settings(self):
        out = dict(DEFAULT_SETTINGS)
        for r in self._q("SELECT key, value FROM settings"):
            out[r["key"]] = json.loads(r["value"])
        return out

    def save_settings(self, values):
        for k, v in values.items():
            if k in DEFAULT_SETTINGS:
                self._q("INSERT OR REPLACE INTO settings VALUES (?, ?)", (k, json.dumps(v)), commit=True)
        return self.settings()

    # ---- projects
    def projects(self, kind=None):
        sql = "SELECT id, kind, name, updated FROM projects"
        rows = self._q(sql + (" WHERE kind=?" if kind else "") + " ORDER BY updated DESC",
                       (kind,) if kind else ())
        return [dict(r) for r in rows]

    def project(self, pid):
        r = self._q("SELECT * FROM projects WHERE id=?", (pid,), one=True)
        if not r:
            return None
        d = dict(r)
        d["data"] = json.loads(d["data"])
        return d

    def save_project(self, pid, kind, name, data):
        now = time.time()
        if pid:
            self._q("UPDATE projects SET name=?, data=?, updated=? WHERE id=?",
                    (name, json.dumps(data), now, pid), commit=True)
            return pid
        return self._q("INSERT INTO projects (kind, name, data, created, updated) VALUES (?,?,?,?,?)",
                       (kind, name, json.dumps(data), now, now), commit=True)

    def delete_project(self, pid):
        self._q("DELETE FROM projects WHERE id=?", (pid,), commit=True)

    # ---- history
    def add_history(self, project_id, kind, data, show_id=None):
        return self._q("INSERT INTO history (project_id, kind, show_id, created, data) VALUES (?,?,?,?,?)",
                       (project_id, kind, show_id, time.time(), json.dumps(data)), commit=True)

    def history(self, project_id=None, show_id=None, include_undone=True):
        sql, args = "SELECT * FROM history WHERE 1=1", []
        if project_id is not None:
            sql += " AND project_id=?"; args.append(project_id)
        if show_id is not None:
            sql += " AND show_id=?"; args.append(show_id)
        if not include_undone:
            sql += " AND undone=0"
        rows = self._q(sql + " ORDER BY created DESC", args)
        out = []
        for r in rows:
            d = dict(r)
            d["data"] = json.loads(d["data"])
            out.append(d)
        return out

    def history_entry(self, hid):
        r = self._q("SELECT * FROM history WHERE id=?", (hid,), one=True)
        if not r:
            return None
        d = dict(r)
        d["data"] = json.loads(d["data"])
        return d

    def mark_undone(self, hid):
        self._q("UPDATE history SET undone=1 WHERE id=?", (hid,), commit=True)

    def used_episodes(self, show_id):
        """{episode_id: output path} for everything already named for this show."""
        used = {}
        for h in self.history(show_id=show_id, include_undone=False):
            for item in h["data"].get("items", []):
                if item.get("ok"):
                    for eid in item.get("episodes", []):
                        used[eid] = item.get("dest")
        return used

    # ---- shows typed in by hand (no database match)
    def add_manual_show(self, name, year, seasons):
        return self._q("INSERT INTO manual_shows (name, year, seasons) VALUES (?,?,?)",
                       (name, year, json.dumps(seasons)), commit=True)

    def manual_show(self, row_id):
        r = self._q("SELECT * FROM manual_shows WHERE id=?", (row_id,), one=True)
        return None if not r else {"id": r["id"], "name": r["name"], "year": r["year"],
                                   "seasons": json.loads(r["seasons"])}

    # ---- web cache (for TVmaze)
    def get(self, url, max_age_days=7):
        r = self._q("SELECT data, fetched FROM http_cache WHERE url=?", (url,), one=True)
        if r and time.time() - r["fetched"] < max_age_days * 86400:
            return json.loads(r["data"])
        return None

    def put(self, url, data):
        self._q("INSERT OR REPLACE INTO http_cache VALUES (?,?,?)",
                (url, json.dumps(data), time.time()), commit=True)

    def purge_cache(self, prefix="", max_age_days=None):
        """Delete cached web data; with max_age_days only the older entries."""
        sql, args = "DELETE FROM http_cache WHERE url LIKE ? ESCAPE '\\'", [prefix.replace("%", "\\%").replace("_", "\\_") + "%"]
        if max_age_days is not None:
            sql += " AND fetched < ?"
            args.append(time.time() - max_age_days * 86400)
        self._q(sql, args, commit=True)
