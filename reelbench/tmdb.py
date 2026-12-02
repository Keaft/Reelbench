"""Movie lookup on TMDB (https://www.themoviedb.org).

This product uses the TMDB API but is not endorsed or certified by TMDB.

Following TMDB's API Terms of Use:
  * every user supplies their own free, non-commercial key (never shipped),
  * cached TMDB data is kept for at most CACHE_DAYS (the terms allow 6 months),
  * requests identify the app with a User-Agent and are paced,
  * the UI shows TMDB's logo and the required notice.

Either credential works: the v4 "API Read Access Token" (a long JWT, sent as
a Bearer header, so it never appears in a URL) or the v3 "API Key" (32 hex
characters, sent as the api_key parameter).  The cache key never contains it.
"""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__

API = "https://api.themoviedb.org/3"
IMAGE_BASE = "https://image.tmdb.org/t/p/w185"
CACHE_DAYS = 30
CACHE_PREFIX = "tmdb:"
MIN_INTERVAL = 0.1          # seconds between requests (well under TMDB's limits)

NOTICE = "This application uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB."


class TmdbError(RuntimeError):
    pass


def is_token(credential):
    """v4 read access tokens are JWTs (dotted, long); v3 keys are 32 hex characters."""
    c = credential.strip()
    return c.count(".") == 2 and len(c) > 60


class Client:
    def __init__(self, credential, cache=None, fetch=None):
        self.credential = (credential or "").strip()
        self.cache = cache
        self._fetch = fetch or self._http
        self._last = 0.0
        self._lock = threading.Lock()

    def _http(self, path, params):
        q = dict(params)
        headers = {"User-Agent": f"Reelbench/{__version__}", "Accept": "application/json"}
        if is_token(self.credential):
            headers["Authorization"] = f"Bearer {self.credential}"
        else:
            q["api_key"] = self.credential
        url = f"{API}{path}?{urllib.parse.urlencode(q)}"
        with self._lock:                                   # pace requests
            wait = MIN_INTERVAL - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise TmdbError("TMDB rejected the key. Check it in Settings.") from None
            if e.code == 429:
                raise TmdbError("TMDB says we're asking too fast. Wait a moment and retry.") from None
            raise TmdbError(f"TMDB error {e.code}") from None
        except urllib.error.URLError as e:
            raise TmdbError(f"Can't reach TMDB: {e.reason}") from None

    def _get(self, path, params):
        if not self.credential:
            raise TmdbError("Add your TMDB key in Settings first.")
        key = CACHE_PREFIX + path + "?" + urllib.parse.urlencode(sorted(params.items()))
        if self.cache:
            hit = self.cache.get(key, CACHE_DAYS)
            if hit is not None:
                return hit
        data = self._fetch(path, params)
        if self.cache:
            self.cache.put(key, data)
        return data

    def search_movie(self, title, year=None):
        title = (title or "").strip()
        if not title:
            return []
        params = {"query": title, "include_adult": "false", "language": "en-US"}
        if year and str(year).isdigit():
            params["year"] = str(year)
        data = self._get("/search/movie", params)
        return [_movie(m) for m in data.get("results", [])[:10]]

    def movie(self, movie_id):
        return _movie(self._get(f"/movie/{int(movie_id)}", {"language": "en-US"}))


def _movie(m):
    date = m.get("release_date") or ""
    poster = m.get("poster_path")
    return {"id": m.get("id"), "title": m.get("title") or "",
            "original_title": m.get("original_title") or "",
            "year": date[:4], "overview": m.get("overview") or "",
            "runtime": m.get("runtime"),
            "poster": f"{IMAGE_BASE}{poster}" if poster else None}


def mask(credential):
    """For logs/UI: never show more than the shape of a credential."""
    c = (credential or "").strip()
    return "" if not c else ("token ····" if is_token(c) else "key ····" + c[-4:])
