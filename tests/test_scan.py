import tempfile
import unittest
from pathlib import Path

from reelbench import scan

TREE = """
Movies/The-Ten-Commandments (1956)/Clip information.txt
Movies/The Ten Commandments (1956) New edit/B1_t00.mkv
Movies/The Ten Commandments (1956) New edit/B1_t01.mkv
Movies/The Ten Commandments (1956) New edit/The Ten Commandments (1956) edit.mkv
Movies/The-Ten-Commandments (1956)/The-Ten-Commandments Disc 1 (1956)_edit.mkv
Movies/The-Ten-Commandments (1956)/The-Ten-Commandments Disc 1 (1956).mkv
Movies/The-Ten-Commandments (1956)/The-Ten-Commandments Disc 2 (1956).mkv
Shows/Horton Hears a Who (1970)/extras/HORTON HEARS A WHO-D1_t00.mkv
Shows/Horton Hears a Who (1970)/extras/HORTON HEARS A WHO-D2_t01.mkv
Shows/Horton Hears a Who (1970)/Horton Hears a Who (1970).mkv
Shows/Sherlock Holmes (1964)/Sherlock-Holmes (2009)/B1_t01.mkv
Shows/Sherlock Holmes (1964)/Sherlock-Holmes (2009)/Sherlock-Holmes (2009).mkv
Shows/Sherlock Holmes (1964)/Sherlock-Holmes (2009)_179511825201/A1_t00.mkv
Shows/Sherlock Holmes (1964)/Sherlock-Holmes (2009)_179511919491/C1_t02.mkv
Shows/The National Parks America's Best Idea (2009)/Amerikas-beste-Idee (2022)/Amerikas-beste-Idee (2022).mkv
Shows/The National Parks America's Best Idea (2009)/Amerikas-beste-Idee (2022)_179521115452/extras/x.txt
Shows/The National Parks America's Best Idea (2009)/Amerikas-beste-Idee (2022)_179521115452/Amerikas-beste-Idee (2022).mkv
Shows/The Smurfs (1981–1989)/THE SMURFS TRUE BLUE FRIENDS-C1_t00.mkv
Shows/The Smurfs (1981–1989)/THE SMURFS TRUE BLUE FRIENDS-D1_t01.mkv
Shows/Thomas-Jefferson (1997–)/D1_t00.mkv
Leftover from edits/Charade (1963)/subtitles.srt
Completed/
Handbrake_Presets/HD_NoCrop.json
"""


def build(root):
    for line in TREE.strip().splitlines():
        p = Path(root, line)
        if line.endswith("/"):
            p.mkdir(parents=True, exist_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x" * 10)


class ScanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        build(cls.tmp.name)
        cls.groups = scan.scan_root(cls.tmp.name)
        cls.by = {g.title.split(" (")[0].replace("-", " "): g for g in cls.groups}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_only_media_categories(self):
        titles = {g.title for g in self.groups}
        self.assertFalse(any("Charade" in t or "HD_NoCrop" in t for t in titles))

    def test_ten_commandments_merged_across_folders(self):
        g = self.by["The Ten Commandments"]
        self.assertEqual(g.kind, "movie")
        self.assertEqual(len(g.folders), 2)
        names = [Path(f.path).name for f in g.candidates()]
        # edits are never sources; disc 1 / disc 2 come in order
        self.assertFalse(any("edit" in n.lower() for n in names))
        self.assertLess(names.index("The-Ten-Commandments Disc 1 (1956).mkv"),
                        names.index("The-Ten-Commandments Disc 2 (1956).mkv"))
        self.assertEqual(sum(f.role == "edit" for f in g.files), 2)

    def test_sherlock_parent_is_the_group(self):
        g = self.by["Sherlock Holmes"]
        self.assertEqual(g.year, 1964)
        self.assertEqual(len(g.folders), 3)
        self.assertEqual({f.disc_tag for f in g.files if f.disc_tag}, {"A1", "B1", "C1"})

    def test_extras_and_main(self):
        g = self.by["Horton Hears a Who"]
        roles = sorted(f.role for f in g.files)
        self.assertEqual(roles, ["extra", "extra", "main"])
        self.assertEqual(g.kind, "show")
        self.assertTrue(any("one episode" in h for h in g.hints))

    def test_timestamp_suffix_folders_group_together(self):
        g = self.by["The National Parks America's Best Idea"]
        self.assertEqual(len(g.folders), 2)

    def test_tags_and_title_index(self):
        g = self.by["The Smurfs"]
        tags = {(f.disc_tag, f.title_index) for f in g.files}
        self.assertEqual(tags, {("C1", 0), ("D1", 1)})
        self.assertEqual(self.by["Thomas Jefferson"].files[0].title_index, 0)

    def test_display_title(self):
        d = scan.display_title
        self.assertEqual(d("The Ten Commandments (1956) New edit"), "The Ten Commandments (1956)")
        self.assertEqual(d("Thomas-Jefferson (1997–)"), "Thomas Jefferson (1997–)")
        self.assertEqual(d("Sherlock-Holmes (2009)_179511825201"), "Sherlock Holmes (2009)")
        self.assertEqual(d("Sherlock Holmes (1964)"), "Sherlock Holmes (1964)")

    def test_norm_title(self):
        self.assertEqual(scan.norm_title("The-Ten-Commandments (1956)_179511825201"),
                         ("the ten commandments", 1956))


if __name__ == "__main__":
    unittest.main()
