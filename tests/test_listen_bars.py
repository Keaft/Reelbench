import subprocess, tempfile, unittest
from pathlib import Path

from reelbench import frames, tools, crop, probe


def _ff(*a):
    subprocess.run([tools.require("ffmpeg"), "-v", "error", "-y", *a], check=True, stdin=subprocess.DEVNULL)


class ListenAndBars(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.two = d / "two.mkv"
        _ff("-f", "lavfi", "-i", "testsrc2=s=320x240:r=10:d=4", "-f", "lavfi", "-i", "sine=f=300:d=4",
            "-f", "lavfi", "-i", "sine=f=900:d=4", "-map", "0:v", "-map", "1:a", "-map", "2:a",
            "-c:v", "libx264", "-c:a", "aac", str(cls.two))
        cls.pillar = d / "pillar.mkv"
        _ff("-f", "lavfi", "-i", "testsrc2=s=320x240:r=10:d=6", "-vf", "pad=427:240:53:0:black",
            "-c:v", "libx264", str(cls.pillar))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _audio_streams(self, p):
        i = probe.media_info(p)
        return len([t for t in i.tracks if t.type == "audio"]), len([t for t in i.tracks if t.type == "video"])

    def test_audio_list(self):
        self.assertEqual(frames._audio_list("0,2"), [0, 2])
        self.assertEqual(frames._audio_list("none"), [])
        self.assertEqual(frames._audio_list(1), [1])

    def test_clip_mixes_selected_tracks(self):
        for sel, want_audio in (("0", 1), ("1", 1), ("0,1", 1), ("none", 0)):
            out = frames.clip(self.two, 0.5, 2.0, sel)
            self.assertEqual(self._audio_streams(out), (want_audio, 1), sel)

    def test_detects_baked_in_bars(self):
        i = probe.media_info(self.pillar)
        v = next(t for t in i.tracks if t.type == "video")
        w, h, x, y = crop.detect(i.path, i.duration, v.width, v.height)
        self.assertLess(w, v.width * 0.9)
        self.assertGreater(x, 40)


if __name__ == "__main__":
    unittest.main()
