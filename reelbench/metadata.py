"""Where movie names come from: your media server first, your own keys as a fallback.

Sources (all optional; typing the name yourself always works):
  server  Jellyfin or Emby.  Asks *your* server's "Identify" search, so the server's own
          metadata providers do the lookup and Reelbench needs no TMDB key at all.
          (Plex has no equivalent lookup API, so Plex users use a TMDB/OMDb key or type names.)
  tmdb    Your own free non-commercial TMDB key (see tmdb.py for the terms we follow).
  omdb    Your own free OMDb key.

Every source returns the same shape:
  {id, title, year, overview, poster, source, tmdb_id, imdb_id}
Nothing from the server or OMDb is cached.
"""
import json
import urllib.error
import urllib.parse
import urllib.request

from . import __version__, tmdb

SOURCES = ("server", "tmdb", "omdb")


class LookupError_(RuntimeError):
    pass


def _http(method, url, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"User-Agent": f"Reelbench/{__version__}", "Accept": "application/json"}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    hdrs.update(headers or {})
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=hdrs, method=method),
                                timeout=20) as r:
        raw = r.read().decode("utf-8")
        return json.loads(raw) if raw.strip() else {}


class Server:
    """Jellyfin or Emby."""

    def __init__(self, kind, url, key, fetch=None):
        self.kind = "emby" if str(kind).lower() == "emby" else "jellyfin"
        self.url = (url or "").strip().rstrip("/")
        self.key = (key or "").strip()
        self._fetch = fetch or _http

    def configured(self):
        return bool(self.url and self.key)

    def _call(self, method, path, body=None):
        if not self.configured():
            raise LookupError_("Add your server address and API key in Settings first.")
        prefix = "/emby" if self.kind == "emby" else ""
        headers = {"X-Emby-Token": self.key,
                   "Authorization": f'MediaBrowser Token="{self.key}"'}
        try:
            return self._fetch(method, f"{self.url}{prefix}{path}", headers, body)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise LookupError_("Your server rejected the API key. Lookup needs an administrator's key "
                                   "(Dashboard → API Keys).") from None
            raise LookupError_(f"Your server answered with error {e.code}.") from None
        except urllib.error.URLError as e:
            raise LookupError_(f"Can't reach your server at {self.url}: {e.reason}") from None
        except (ValueError, OSError) as e:
            raise LookupError_(f"Unexpected answer from your server: {e}") from None

    def ping(self):
        info = self._call("GET", "/System/Info")
        return f"{info.get('ServerName', 'server')} ({info.get('ProductName', self.kind)} {info.get('Version', '')})".strip()

    def _search(self, what, title, year):
        info = {"Name": title}
        if year and str(year).isdigit():
            info["Year"] = int(year)
        data = self._call("POST", f"/Items/RemoteSearch/{what}", {"SearchInfo": info})
        return [_from_server(x) for x in (data if isinstance(data, list) else [])][:10]

    def search_movie(self, title, year=None):
        return self._search("Movie", title, year)

    def search_series(self, title, year=None):
        return self._search("Series", title, year)


def _from_server(x):
    ids = x.get("ProviderIds") or {}
    return {"id": ids.get("Tmdb") or ids.get("Imdb") or x.get("Name"),
            "title": x.get("Name") or "", "year": str(x.get("ProductionYear") or ""),
            "overview": x.get("Overview") or "", "poster": x.get("ImageUrl"),
            "source": "server", "tmdb_id": ids.get("Tmdb"), "imdb_id": ids.get("Imdb")}


class Omdb:
    API = "https://www.omdbapi.com/"

    def __init__(self, key, fetch=None):
        self.key = (key or "").strip()
        self._fetch = fetch or _http

    def configured(self):
        return bool(self.key)

    def search_movie(self, title, year=None):
        if not self.configured():
            raise LookupError_("Add your OMDb key in Settings first.")
        q = {"apikey": self.key, "s": title, "type": "movie"}
        if year and str(year).isdigit():
            q["y"] = str(year)
        try:
            data = self._fetch("GET", f"{self.API}?{urllib.parse.urlencode(q)}")
        except urllib.error.HTTPError as e:
            raise LookupError_("OMDb rejected the key. Check it in Settings." if e.code == 401
                               else f"OMDb error {e.code}") from None
        except urllib.error.URLError as e:
            raise LookupError_(f"Can't reach OMDb: {e.reason}") from None
        if data.get("Response") == "False":
            if "not found" in (data.get("Error") or "").lower():
                return []
            raise LookupError_(f"OMDb: {data.get('Error', 'unknown error')}")
        return [{"id": m.get("imdbID"), "title": m.get("Title", ""), "year": (m.get("Year") or "")[:4],
                 "overview": "", "poster": None if m.get("Poster") in (None, "N/A") else m.get("Poster"),
                 "source": "omdb", "tmdb_id": None, "imdb_id": m.get("imdbID")}
                for m in data.get("Search", [])[:10]]


class Hub:
    """Picks the source and returns uniform results."""

    def __init__(self, settings, cache=None, fetch=None, tmdb_fetch=None):
        self.settings = settings
        self.server = Server(settings.get("server_type"), settings.get("server_url"),
                             settings.get("server_key"), fetch=fetch)
        self.tmdb = tmdb.Client(settings.get("tmdb_key"), cache=cache, fetch=tmdb_fetch)
        self.omdb = Omdb(settings.get("omdb_key"), fetch=fetch)

    def available(self):
        out = []
        if self.server.configured():
            out.append("server")
        if self.tmdb.credential:
            out.append("tmdb")
        if self.omdb.configured():
            out.append("omdb")
        return out

    def pick(self, source=None):
        source = source or self.settings.get("metadata_source") or "auto"
        avail = self.available()
        if source == "auto":
            if not avail:
                raise LookupError_("No lookup source is set up. Connect your media server in Settings, "
                                   "add a TMDB or OMDb key, or just type the name yourself.")
            return avail[0]
        if source not in SOURCES:
            raise LookupError_(f"Unknown lookup source: {source}")
        if source not in avail:
            raise LookupError_(f"{source} isn't set up yet. Add it in Settings.")
        return source

    def search_movie(self, title, year=None, source=None):
        src = self.pick(source)
        if src == "server":
            res = self.server.search_movie(title, year)
        elif src == "omdb":
            res = self.omdb.search_movie(title, year)
        else:
            res = self.tmdb.search_movie(title, year)
            for r in res:
                r.update(source="tmdb", tmdb_id=r["id"], imdb_id=None)
        return {"source": src, "available": self.available(), "results": res}

    def test(self, source):
        src = self.pick(source)
        if src == "server":
            return {"ok": True, "message": "Connected to " + self.server.ping()}
        if src == "omdb":
            self.omdb.search_movie("Casablanca", 1942)
            return {"ok": True, "message": "OMDb key works."}
        self.tmdb.search_movie("Casablanca", 1942)
        return {"ok": True, "message": "TMDB key works."}
