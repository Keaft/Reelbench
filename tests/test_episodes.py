import unittest

from reelbench import episodes as E


def ep(n, name, season=1, runtime=30):
    return {"id": 100 + n, "season": season, "number": n, "name": name, "runtime": runtime}


EPS = [ep(i, f"Ep {i}") for i in range(1, 11)]


class SuggestTests(unittest.TestCase):
    def files(self, *mins):
        return [{"path": f"t{i:02d}", "duration": m * 60} for i, m in enumerate(mins)]

    def test_playall_extra_double(self):
        s = E.suggest(self.files(88, 22, 23, 44, 4, 22), EPS)
        self.assertEqual([s[f"t{i:02d}"]["kind"] for i in range(6)],
                         ["playall", "episode", "episode", "double", "extra", "episode"])
        self.assertEqual(s["t03"]["episodes"], [103, 104])
        self.assertEqual(s["t05"]["episodes"], [105])

    def test_continues_after_used(self):
        s = E.suggest(self.files(22, 22), EPS, used_ids={101, 102, 103})
        self.assertEqual([v["episodes"] for v in s.values()], [[104], [105]])

    def test_start_override(self):
        s = E.suggest(self.files(22), EPS, used_ids={101}, start_id=101)
        self.assertEqual(s["t00"]["episodes"], [101])


class NamingTests(unittest.TestCase):
    def test_single(self):
        self.assertEqual(E.episode_relpath("Lost", "2004", [ep(3, "Tabula Rasa")]),
                         "Lost (2004)/Season 01/Lost S01E03 - Tabula Rasa.mkv")

    def test_double_same_title(self):
        rel = E.episode_relpath("Lost", "2004", [ep(2, "Pilot (2)"), ep(1, "Pilot (1)")])
        self.assertEqual(rel, "Lost (2004)/Season 01/Lost S01E01-E02 - Pilot.mkv")

    def test_unsafe_chars(self):
        rel = E.episode_relpath("Star Trek: TNG", "1987", [ep(1, "Who? Me/You")])
        self.assertEqual(rel, "Star Trek - TNG (1987)/Season 01/Star Trek - TNG S01E01 - Who Me-You.mkv")

    def test_validate(self):
        probs = E.validate({"a": {"episodes": [101]}, "b": {"episodes": [101]},
                            "c": {"episodes": [103, 105]}}, EPS)
        self.assertEqual(len(probs), 2)

    def test_specials_numbered(self):
        raw = [{"id": 1, "season": 1, "number": 1, "name": "A", "type": "regular"},
               {"id": 2, "season": 1, "number": None, "name": "Xmas", "airdate": "2001-12-24",
                "type": "significant_special"}]
        out = E.normalize_episodes(raw)
        self.assertEqual([(e["season"], e["number"]) for e in out], [(1, 1), (0, 1)])


if __name__ == "__main__":
    unittest.main()
