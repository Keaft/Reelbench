import tempfile
import unittest
import urllib.error
from pathlib import Path

from reelbench import episodes, metadata
from reelbench.jobs import JobQueue
from reelbench.store import Store
from reelbench.web.actions import App

SERVER_REPLY = [{"Name": "The Ten Commandments", "ProductionYear": 1956, "ImageUrl": "http://img/p.jpg",
                 "Overview": "Moses.", "ProviderIds": {"Tmdb": "6844", "Imdb": "tt0049833"}}]


class Rec:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def __call__(self, method, url, headers=None, body=None):
        self.calls.append((method, url, headers or {}, body))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


class ServerTests(unittest.TestCase):
    def test_jellyfin_remote_search(self):
        rec = Rec(SERVER_REPLY)
        r = metadata.Server("jellyfin", "http://nas:8096/", "KEY", fetch=rec).search_movie("Ten Commandments", "1956")
        method, url, headers, body = rec.calls[0]
        self.assertEqual((method, url), ("POST", "http://nas:8096/Items/RemoteSearch/Movie"))
        self.assertEqual(headers["X-Emby-Token"], "KEY")
        self.assertEqual(body, {"SearchInfo": {"Name": "Ten Commandments", "Year": 1956}})
        self.assertEqual((r[0]["title"], r[0]["year"], r[0]["tmdb_id"], r[0]["source"]),
                         ("The Ten Commandments", "1956", "6844", "server"))

    def test_emby_uses_its_prefix_and_series_endpoint(self):
        rec = Rec([])
        metadata.Server("emby", "http://nas:8096", "K", fetch=rec).search_series("Sherlock")
        self.assertEqual(rec.calls[0][1], "http://nas:8096/emby/Items/RemoteSearch/Series")
        self.assertEqual(rec.calls[0][3], {"SearchInfo": {"Name": "Sherlock"}})

    def test_bad_key_is_explained(self):
        err = urllib.error.HTTPError("u", 401, "no", {}, None)
        with self.assertRaises(metadata.LookupError_) as c:
            metadata.Server("jellyfin", "http://x", "k", fetch=Rec(err)).search_movie("x")
        self.assertIn("API key", str(c.exception))

    def test_unreachable_server(self):
        err = urllib.error.URLError("refused")
        with self.assertRaises(metadata.LookupError_) as c:
            metadata.Server("jellyfin", "http://x", "k", fetch=Rec(err)).ping()
        self.assertIn("Can't reach", str(c.exception))

    def test_unconfigured(self):
        with self.assertRaises(metadata.LookupError_):
            metadata.Server("jellyfin", "", "").search_movie("x")


class OmdbTests(unittest.TestCase):
    def test_maps_results_and_not_found(self):
        ok = {"Response": "True", "Search": [{"Title": "Casablanca", "Year": "1942", "imdbID": "tt0034583", "Poster": "N/A"}]}
        r = metadata.Omdb("K", fetch=Rec(ok)).search_movie("Casablanca", 1942)
        self.assertEqual((r[0]["title"], r[0]["year"], r[0]["imdb_id"], r[0]["poster"]),
                         ("Casablanca", "1942", "tt0034583", None))
        nf = {"Response": "False", "Error": "Movie not found!"}
        self.assertEqual(metadata.Omdb("K", fetch=Rec(nf)).search_movie("zzz"), [])


class HubTests(unittest.TestCase):
    def test_auto_prefers_server_then_tmdb_then_omdb(self):
        base = {"metadata_source": "auto", "server_type": "jellyfin"}
        hub = metadata.Hub(dict(base, omdb_key="o"))
        self.assertEqual(hub.pick(), "omdb")
        hub = metadata.Hub(dict(base, omdb_key="o", tmdb_key="t" * 32))
        self.assertEqual(hub.pick(), "tmdb")
        hub = metadata.Hub(dict(base, omdb_key="o", tmdb_key="t" * 32, server_url="http://x", server_key="k"))
        self.assertEqual(hub.pick(), "server")
        self.assertEqual(hub.available(), ["server", "tmdb", "omdb"])

    def test_nothing_configured_says_how_to_continue(self):
        with self.assertRaises(metadata.LookupError_) as c:
            metadata.Hub({"metadata_source": "auto"}).search_movie("x")
        self.assertIn("type the name", str(c.exception))

    def test_chosen_source_must_be_set_up(self):
        with self.assertRaises(metadata.LookupError_):
            metadata.Hub({"metadata_source": "omdb"}).pick()


class ManualShowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = App(Store(Path(self.tmp.name, "t.db")), JobQueue(), lookup=None)

    def tearDown(self):
        self.tmp.cleanup()

    def test_typed_show_gets_episodes_without_titles(self):
        show = self.app.tv_manual("Smurfs True Blue Friends", "1981", [3, 2])
        self.assertLess(show["id"], 0)
        data = self.app.tv_episodes(show["id"])
        eps = data["episodes"]
        self.assertEqual([(e["season"], e["number"]) for e in eps], [(1, 1), (1, 2), (1, 3), (2, 1), (2, 2)])
        self.assertEqual(len({e["id"] for e in eps}), 5)
        rel = episodes.episode_relpath(show["name"], show["year"], [eps[3]])
        self.assertEqual(rel, "Smurfs True Blue Friends (1981)/Season 02/Smurfs True Blue Friends S02E01.mkv")

    def test_two_typed_shows_never_share_ids(self):
        a = self.app.tv_manual("A", "", [2])
        b = self.app.tv_manual("A", "", [2])
        ids = {e["id"] for s in (a, b) for e in self.app.tv_episodes(s["id"])["episodes"]}
        self.assertEqual(len(ids), 4)

    def test_validation(self):
        with self.assertRaises(ValueError):
            self.app.tv_manual("", "", [3])
        with self.assertRaises(ValueError):
            self.app.tv_manual("X", "", [])


if __name__ == "__main__":
    unittest.main()
