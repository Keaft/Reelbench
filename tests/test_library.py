import tempfile, unittest
from pathlib import Path

from reelbench import organize, scan


def mk(root, rel):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * 10)


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        mk(self.d, "Movies/Alien (1979)/Alien (1979).mkv")
        mk(self.d, "Rips/The Ten Commandments (1956)/A1_t01.mkv")
        mk(self.d, "Rips/The Ten Commandments (1956)/B1_t01.mkv")
        mk(self.d, "Rips/Loose Movie (2001) Disc 1.mkv")
        mk(self.d, "Rips/Loose Movie (2001) Disc 2.mkv")
        mk(self.d, "Rips/Some Show (1990)/E1_t01.mkv")
        mk(self.d, "Loose Thing (1999).mkv")

    def tearDown(self):
        self.tmp.cleanup()

    def test_loose_files_grouped_and_year_kept(self):
        m = scan.scan_library(self.d)
        keys = {g["key"]: g for g in m["groups"]}
        self.assertEqual(keys["loose movie|2001"]["file_count"], 2)
        self.assertIn("loose thing|1999", keys)
        self.assertTrue(m["needs_organizing"])

    def test_overrides_and_signature(self):
        sig = scan.scan_library(self.d)["sig"]
        m = scan.scan_library(self.d, {"some show|1990": "ignore", "the ten commandments|1956": "movie"})
        self.assertEqual(m["ignored"], 1)
        self.assertNotIn("some show|1990", [g["key"] for g in m["groups"]])
        self.assertNotEqual(m["sig"], sig)

    def test_organize_move_and_undo(self):
        ov = {"some show|1990": "show", "the ten commandments|1956": "movie",
              "loose movie|2001": "movie", "loose thing|1999": "movie"}
        groups, _ = scan.scan_library_groups(self.d, ov)
        plan = organize.plan_moves(self.d, groups)
        self.assertEqual(len(plan["moves"]), 4 + 1)
        before = sorted(p.relative_to(self.d) for p in self.d.rglob("*") if p.is_file())
        items = organize.apply_moves(plan["moves"])
        self.assertTrue(all(i["ok"] for i in items))
        self.assertTrue((self.d / "Shows/Some Show (1990)/E1_t01.mkv").exists())
        self.assertTrue((self.d / "Movies/Loose Movie (2001)/Loose Movie (2001) Disc 2.mkv").exists())
        organize.undo_moves(items)
        self.assertEqual(before, sorted(p.relative_to(self.d) for p in self.d.rglob("*") if p.is_file()))

    def test_never_overwrites(self):
        mk(self.d, "Movies/The Ten Commandments (1956)/old.mkv")
        groups, _ = scan.scan_library_groups(self.d, {"the ten commandments|1956": "movie"})
        plan = organize.plan_moves(self.d, groups)
        self.assertTrue(any("already there" in s["reason"] for s in plan["skipped"]))


if __name__ == "__main__":
    unittest.main()
