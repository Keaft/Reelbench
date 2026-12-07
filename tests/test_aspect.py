import shutil
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

from reelbench import aspect, joincut
from reelbench.probe import Track


class AspectMath(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(aspect.parse("16:9"), Fraction(16, 9))
        self.assertEqual(aspect.parse("16/9"), Fraction(16, 9))
        self.assertEqual(aspect.parse("2.35"), Fraction(47, 20))
        self.assertEqual(aspect.parse("2.35:1"), Fraction(47, 20))
        for keep in (None, "", " ", "keep"):
            self.assertIsNone(aspect.parse(keep))
        for bad in ("wide", "0", "9:1", "1:0", "16:9:1"):
            with self.assertRaises(ValueError):
                aspect.parse(bad)

    def test_sar_and_sizes(self):
        # 720x480 shown as 16:9 needs pixels 32/27 wide
        self.assertEqual(aspect.sar_for(Fraction(16, 9), 720, 480), Fraction(32, 27))
        self.assertEqual(aspect.display_size(Fraction(16, 9), 480), (853, 480))
        self.assertEqual(aspect.square_size(Fraction(16, 9), 480), (854, 480))   # even width
        # after cropping to 720x360, a 2.35 picture
        s = aspect.sar_for(Fraction("2.35"), 720, 360)
        self.assertAlmostEqual(float(s) * 720 / 360, 2.35, places=3)

    def test_label(self):
        self.assertEqual(aspect.label(Fraction(16, 9)), "16:9")
        self.assertEqual(aspect.label(Fraction(24, 10)), "2.40:1")
        self.assertEqual(aspect.label(None), "as in the source")


class LosslessFlag(unittest.TestCase):
    def plan(self, text):
        v = Track(id=0, type="video", codec="MPEG-2", width=720, height=480)
        a = Track(id=1, type="audio", codec="AC-3")
        return SimpleNamespace(job=SimpleNamespace(aspect=text), kept_tracks=[[v, a]])

    def test_display_dimensions_for_the_video_track(self):
        self.assertEqual(joincut._aspect_args(self.plan("16:9")), ["--display-dimensions", "0:853x480"])

    def test_nothing_when_keeping(self):
        self.assertEqual(joincut._aspect_args(self.plan(None)), [])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class RenderEndToEnd(unittest.TestCase):
    """Re-encode a tiny 4:3-flagged clip and read the shape back."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.src = Path(cls.tmp.name, "src.mkv")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=720x480:rate=24:duration=2",
                        "-f", "lavfi", "-i", "sine=duration=2", "-vf", "setsar=8/9", "-c:v", "libx264",
                        "-c:a", "ac3", "-shortest", str(cls.src)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def shape(self, path):
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=width,height,display_aspect_ratio", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True, check=True).stdout.strip()
        w, h, dar = out.split(",")
        return int(w), int(h), dar

    def run_render(self, name, *extra):
        out = Path(self.tmp.name, name)
        repo = Path(__file__).resolve().parent.parent
        r = subprocess.run(["python3", str(repo / "reelbench.py"), "render", str(self.src), "-o", str(out),
                            "--speed", "ultrafast", "-y", *extra], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return out

    def test_flag_only_keeps_pixels(self):
        self.assertEqual(self.shape(self.run_render("a.mkv", "--aspect", "16:9")), (720, 480, "16:9"))

    def test_square_pixels_resizes(self):
        w, h, _ = self.shape(self.run_render("b.mkv", "--aspect", "16:9", "--square-pixels"))
        self.assertEqual((w, h), (854, 480))

    def test_target_is_the_cropped_picture(self):
        w, h, dar = self.shape(self.run_render("c.mkv", "--crop", "60:60:0:0", "--aspect", "2.35"))
        self.assertEqual((w, h, dar), (720, 360, "47:20"))


if __name__ == "__main__":
    unittest.main()
