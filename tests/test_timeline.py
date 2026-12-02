import unittest

from reelbench import avidemux, timecode
from reelbench.timeline import (
    Chapter, Joined, Range, joined_chapters, keeps_from_removes, map_time,
    remap_chapters, snap_ranges,
)


class TimecodeTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(timecode.parse("90"), 90)
        self.assertEqual(timecode.parse("1:30"), 90)
        self.assertEqual(timecode.parse("1:02:03.25"), 3723.25)

    def test_range_with_disc(self):
        self.assertEqual(timecode.parse_range("d2@0:05-0:06"), (1, 5.0, 6.0))
        self.assertEqual(timecode.parse_range("1:00:00-1:02:00"), (None, 3600.0, 3720.0))
        with self.assertRaises(ValueError):
            timecode.parse_range("5-4")

    def test_fmt_mkv(self):
        self.assertEqual(timecode.fmt_mkv(3723.25), "01:02:03.250000000")


class TimelineTests(unittest.TestCase):
    def test_joined_offsets(self):
        j = Joined([100.0, 50.0])
        self.assertEqual(j.offsets, [0.0, 100.0])
        self.assertEqual(j.total, 150.0)
        self.assertEqual(j.locate(120.0), (1, 20.0))
        self.assertEqual(j.to_joined(1, 5.0), 105.0)

    def test_keeps_from_removes(self):
        keeps = keeps_from_removes([Range(10, 20), Range(15, 30), Range(90, 200)], 100)
        self.assertEqual(keeps, [Range(0, 10), Range(30, 90)])

    def test_map_time(self):
        keeps = [Range(0, 10), Range(30, 90)]
        self.assertEqual(map_time(5, keeps), (5, False))
        self.assertEqual(map_time(40, keeps), (20, False))
        self.assertEqual(map_time(20, keeps), (10, True))     # inside a cut -> next cut point
        self.assertEqual(map_time(95, keeps), (None, True))   # after the end

    def test_snap(self):
        keeps = snap_ranges([Range(0, 10.2), Range(30.1, 90)], lambda t: float(int(t) + (t % 1 > 0)))
        self.assertEqual(keeps, [Range(0, 11), Range(31, 90)])


class ChapterTests(unittest.TestCase):
    def test_disc_two_chapters_are_offset(self):
        j = Joined([100.0, 50.0])
        chaps = joined_chapters([[Chapter(0), Chapter(40)], [Chapter(0), Chapter(25)]], j)
        self.assertEqual([c.time for c in chaps], [0, 40, 100, 125])

    def test_disc_without_chapters_gets_one_at_start(self):
        j = Joined([100.0, 50.0])
        chaps = joined_chapters([[Chapter(0)], []], j)
        self.assertEqual([c.time for c in chaps], [0, 100])

    def test_remap_shifts_and_moves(self):
        # Two discs 100 + 50. Remove disc-1 credits 90-100 and disc-2 recap 100-110.
        keeps = [Range(0, 90), Range(110, 150)]
        chaps = [Chapter(0, "Chapter 1"), Chapter(40, "Chapter 2"),
                 Chapter(100, "Chapter 1"), Chapter(125, "Chapter 2")]
        out = remap_chapters(chaps, keeps)
        # disc-2 ch1 (100) was inside the cut -> moved to the cut point (90)
        self.assertEqual([round(c.time, 3) for c in out], [0, 40, 90, 105])
        self.assertEqual([c.title for c in out],
                         ["Chapter 01", "Chapter 02", "Chapter 03", "Chapter 04"])
        self.assertTrue(out[2].moved)

    def test_remap_collapses_and_keeps_later_identity(self):
        keeps = [Range(0, 50), Range(70, 100)]
        chaps = [Chapter(0, "Intro"), Chapter(55, "Ambush"), Chapter(65, "Escape"), Chapter(80, "End")]
        out = remap_chapters(chaps, keeps)
        self.assertEqual([(round(c.time), c.title) for c in out],
                         [(0, "Intro"), (50, "Escape"), (60, "End")])

    def test_remap_named_titles_kept(self):
        keeps = [Range(10, 100)]
        chaps = [Chapter(0, "Logos"), Chapter(30, "Opening")]
        out = remap_chapters(chaps, keeps)
        self.assertEqual([(round(c.time), c.title) for c in out], [(0, "Logos"), (20, "Opening")])

    def test_chapters_after_end_dropped(self):
        out = remap_chapters([Chapter(0), Chapter(95)], [Range(0, 90)])
        self.assertEqual(len(out), 1)


class AvidemuxTests(unittest.TestCase):
    SAMPLE = '''#PY  <- Needed to identify #
#--automatically built--
adm = Avidemux()
if not adm.loadVideo("/rips/Some Movie/title_t00.mkv"):
    raise("Cannot load /rips/Some Movie/title_t00.mkv")
if not adm.appendVideo("/rips/Some Movie/title_t01.mkv"):
    raise("Cannot append /rips/Some Movie/title_t01.mkv")
adm.clearSegments()
adm.addSegment(0, 0, 90000000)
adm.addSegment(1, 10000000, 40000000)
adm.markerA = 0
adm.markerB = 130000000
adm.videoCodec("Copy")
'''

    def test_parse(self):
        proj = avidemux.parse(self.SAMPLE)
        self.assertEqual(proj.videos, ["/rips/Some Movie/title_t00.mkv",
                                       "/rips/Some Movie/title_t01.mkv"])
        self.assertEqual(proj.segments, [(0, 0.0, 90.0), (1, 10.0, 50.0)])


if __name__ == "__main__":
    unittest.main()
