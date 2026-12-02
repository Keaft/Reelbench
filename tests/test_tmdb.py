import tempfile
import time
import unittest
from pathlib import Path

from reelbench import tmdb
from reelbench.jobs import JobQueue
from reelbench.store import Store
from reelbench.web.actions import App

TOKEN = "eyJhbGciOiJIUzI1NiJ9." + "a" * 60 + "." + "b" * 20
KEY = "0123456789abcdef0123456789abcdef"

RESULT = {"results": [{"id": 6844, "title": "The Ten Commandments", "release_date": "1956-10-05",
                       "overview": "Moses.", "poster_path": "/p.jpg"}]}


class Fake:
    def __init__(self):
        self.calls = []

    def __call__(self, path, params):
        self.calls.append((path, dict(params)))
        return RESULT if path == "/search/movie" else dict(RESULT["results"][0], runtime=220)


class TmdbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name, "t.db"))
        self.fake = Fake()

    def tearDown(self):
        self.tmp.cleanup()

    def test_credential_kinds(self):
        self.assertTrue(tmdb.is_token(TOKEN))
        self.assertFalse(tmdb.is_token(KEY))

    def test_search_shapes_results(self):
        c = tmdb.Client(KEY, fetch=self.fake)
        r = c.search_movie("Ten Commandments", 1956)
        self.assertEqual(r[0]["year"], "1956")
        self.assertTrue(r[0]["poster"].endswith("/p.jpg"))
        self.assertEqual(self.fake.calls[0][1]["year"], "1956")

    def test_no_key_is_a_clear_error(self):
        with self.assertRaises(tmdb.TmdbError):
            tmdb.Client("", fetch=self.fake).search_movie("x")

    def test_cache_hits_and_never_contains_the_credential(self):
        c = tmdb.Client(TOKEN, cache=self.store, fetch=self.fake)
        c.search_movie("Ten Commandments")
        c.search_movie("Ten Commandments")
        self.assertEqual(len(self.fake.calls), 1)
        urls = [r["url"] for r in self.store.db.execute("SELECT url FROM http_cache")]
        self.assertTrue(urls and all(u.startswith(tmdb.CACHE_PREFIX) for u in urls))
        self.assertFalse(any(TOKEN in u or "api_key" in u for u in urls))

    def test_old_entries_are_purged_but_tvmaze_cache_is_kept(self):
        old = time.time() - 40 * 86400
        self.store.put("tmdb:/old", {"a": 1})
        self.store.put("https://api.tvmaze.com/x", {"b": 1})
        self.store.db.execute("UPDATE http_cache SET fetched=?", (old,))
        self.store.db.commit()
        self.store.purge_cache(tmdb.CACHE_PREFIX, tmdb.CACHE_DAYS)
        left = [r["url"] for r in self.store.db.execute("SELECT url FROM http_cache")]
        self.assertEqual(left, ["https://api.tvmaze.com/x"])

    def test_purge_prefix_escapes_wildcards(self):
        self.store.put("tmdb:/a", {})
        self.store.put("tmdbX/a", {})
        self.store.purge_cache("tmdb:")
        left = [r["url"] for r in self.store.db.execute("SELECT url FROM http_cache")]
        self.assertEqual(left, ["tmdbX/a"])

    def test_key_is_write_only_through_the_app(self):
        app = App(self.store, JobQueue(), lookup=None, tmdb_fetch=self.fake)
        s = app.save_settings({"tmdb_key": KEY, "inbox": ""})
        self.assertEqual(s["tmdb_key"], "")
        self.assertTrue(s["tmdb_key_set"])
        self.assertEqual(app.public_settings()["tmdb_key"], "")
        # blank box keeps the saved key
        app.save_settings({"tmdb_key": ""})
        self.assertTrue(app.public_settings()["tmdb_key_set"])
        self.assertEqual(app.movie_search("Ten Commandments")["results"][0]["id"], 6844)
        # removing it also clears cached TMDB data
        s = app.save_settings({"tmdb_key_clear": True})
        self.assertFalse(s["tmdb_key_set"])
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM http_cache").fetchone()[0], 0)

    def test_mask(self):
        self.assertEqual(tmdb.mask(TOKEN), "token ····")
        self.assertNotIn(KEY[:-4], tmdb.mask(KEY))


if __name__ == "__main__":
    unittest.main()
