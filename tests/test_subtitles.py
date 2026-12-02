import struct
import unittest

from reelbench import subtitles as S
from reelbench.subtitles import DiscMap, Piece


def dmap(*pieces):
    return DiscMap([Piece(0, s, e, o) for s, e, o in pieces])


# keep 0-40 (-> 0), cut 40-50, keep 50-100 (-> 40)
MAP = dmap((0, 40, 0), (50, 100, 40))


class TextTests(unittest.TestCase):
    def test_srt_round_trip_and_clip(self):
        srt = "1\n00:00:10,000 --> 00:00:12,000\nHello\n\n2\n00:00:39,000 --> 00:00:52,000\nAcross\ncut\n\n3\n00:00:45,000 --> 00:00:47,000\nGone\n"
        events = S.retime_text_events(S.parse_srt(srt), MAP)
        self.assertEqual([(round(a, 3), round(b, 3), t) for a, b, t in events], [
            (10, 12, "Hello"),
            (39, 40, "Across\ncut"),      # trimmed at the cut
            (40, 42, "Across\ncut"),      # ...and continues after it
        ])
        out = S.write_srt(events)
        self.assertIn("00:00:40,000 --> 00:00:42,000", out)

    def test_ass(self):
        ass = ("[Script Info]\nTitle: x\n\n[Events]\n"
               "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
               "Dialogue: 0,0:00:55.00,0:00:57.50,Default,,0,0,0,,Hi, there\n")
        header, events = S.parse_ass(ass)
        out = S.write_ass(header, S.retime_ass(events, MAP))
        self.assertIn("Dialogue: 0,0:00:45.00,0:00:47.50,Default,,0,0,0,,Hi, there", out)
        self.assertIn("Format: Layer", out)


def pcs(pts, objects, state=0x80, comp=1):
    data = struct.pack(">HHBHBBBB", 1920, 1080, 0x10, comp, state, 0, 0, objects)
    data += b"\x00" * (8 * objects)
    return S.Segment(pts, 0, S.PCS, data)


def ds(t, objects, state=0x80):
    pts = round(t * 90000)
    segs = [pcs(pts, objects, state), S.Segment(pts, 0, S.WDS, b"\x01" + b"\x00" * 9)]
    if objects:
        segs.append(S.Segment(pts, 0, 0x15, b"objectdata"))
    segs.append(S.Segment(pts, 0, S.END, b""))
    return S.DisplaySet(segs)


class PgsTests(unittest.TestCase):
    def test_parse_round_trip(self):
        sets = [ds(1, 1), ds(3, 0)]
        raw = b"".join(s.to_bytes() for s in sets)
        back = S.parse_sup(raw)
        self.assertEqual(len(back), 2)
        self.assertEqual(back[0].objects, 1)
        self.assertEqual(back[1].objects, 0)
        self.assertEqual(b"".join(s.to_bytes() for s in back), raw)

    def test_shift_drop_clear_and_carry(self):
        sets = [
            ds(10, 1), ds(12, 0),     # normal subtitle in kept part
            ds(39, 1), ds(41, 0),     # on screen across the cut start -> cleared at 40
            ds(45, 1), ds(48, 0),     # entirely inside the cut -> dropped
            ds(49, 1), ds(52, 0),     # starts inside cut, still up at 50 -> re-shown at 40
            ds(60, 1), ds(62, 0),     # shifted by -10
        ]
        out = S.retime_pgs(sets, MAP)
        got = [(round(s.time, 3), s.objects) for s in out]
        self.assertEqual(got, [
            (10, 1), (12, 0),
            (39, 1), (39.999, 0),     # inserted clear at end of piece 1
            (40, 1),                  # carried-over subtitle at resume point
            (42, 0),                  # its original clear (52 -> 42)
            (50, 1), (52, 0),
        ])
        # the inserted clear is a valid display set: PCS + WDS + END
        clear = out[3]
        self.assertEqual([seg.type for seg in clear.segments], [S.PCS, S.WDS, S.END])


class VobSubTests(unittest.TestCase):
    IDX = ("# VobSub index file, v7 (do not modify this line!)\n"
           "size: 720x480\npalette: 000000, ffffff\n\nid: en, index: 0\n"
           "timestamp: 00:00:10:000, filepos: 000000000\n"
           "timestamp: 00:00:45:000, filepos: 000000800\n"
           "timestamp: 00:00:60:500, filepos: 000001000\n")

    def test_retime(self):
        header, entries = S.parse_idx(self.IDX)
        out = S.retime_idx(entries, MAP)
        self.assertEqual([(round(t, 3), p) for t, p in out], [(10, 0), (50.5, 0x1000)])
        text = S.write_idx(header, out)
        self.assertIn("timestamp: 00:00:50:500, filepos: 000001000", text)
        self.assertIn("palette: 000000, ffffff", text)

    def test_merge_two_discs(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            files = []
            for n in (1, 2):
                idx = tmp / f"d{n}.idx"
                idx.write_text(self.IDX, encoding="latin-1")
                idx.with_suffix(".sub").write_bytes(bytes([n]) * 0x2000)
                files.append(idx)
            maps = [dmap((0, 100, 0)), dmap((0, 100, 100))]
            path, count = S.build_track("idx", files, maps, tmp / "out")
            header, entries = S.parse_idx(path.read_text("latin-1"))
            self.assertEqual(count, 6)
            # disc 2 entries point into the second half of the merged .sub
            self.assertEqual(entries[3], (110.0, 0x2000))
            sub = path.with_suffix(".sub").read_bytes()
            self.assertEqual(sub[0x2000], 2)


if __name__ == "__main__":
    unittest.main()
