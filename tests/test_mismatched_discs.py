import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from reelbench import tracks
from reelbench.probe import Track


def audio(i, codec, ch, lang="eng", name=""):
    return Track(id=i, type="audio", codec=codec, language=lang, name=name, channels=ch)


class MatchPlan(unittest.TestCase):
    def test_pairs_main_track_even_when_layout_differs(self):
        d1 = [Track(id=0, type="video", codec="h264"), audio(1, "AC-3", 6), audio(2, "AAC", 2, name="Commentary")]
        d2 = [Track(id=0, type="video", codec="h264"), audio(1, "AAC", 2, name="Commentary"),
              audio(2, "DTS", 6), audio(3, "AAC", 2, lang="fre")]
        plan = tracks.default_plan(d1)
        self.assertIsNone(tracks.adapt_plan(plan, d2))
        new, _ = tracks.match_plan(plan, d2)
        kept = [t["id"] for t in new["tracks"] if t["keep"] and t["type"] == "audio"]
        self.assertEqual(kept, [2])                      # the English 5.1, not the commentary or French


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class RenderMismatched(unittest.TestCase):
    def test_two_raw_discs_with_different_tracks_render(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            base = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=24:duration=2"]
            a, b = d / "a.mkv", d / "b.mkv"
            subprocess.run(base + ["-f", "lavfi", "-i", "sine=duration=2", "-f", "lavfi", "-i", "sine=duration=2",
                                   "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264",
                                   "-c:a:0", "ac3", "-ac:a:0", "6", "-c:a:1", "aac", "-metadata:s:a:1", "title=Commentary",
                                   str(a)], check=True)
            subprocess.run(base + ["-f", "lavfi", "-i", "sine=duration=2", "-f", "lavfi", "-i", "sine=duration=2",
                                   "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264",
                                   "-c:a:0", "aac", "-metadata:s:a:0", "title=Commentary", "-c:a:1", "ac3", "-ac:a:1", "6",
                                   str(b)], check=True)
            out = d / "out.mkv"
            repo = Path(__file__).resolve().parent.parent
            r = subprocess.run(["python3", str(repo / "reelbench.py"), "render", str(a), str(b), "-o", str(out),
                                "--speed", "ultrafast", "-y"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            info = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,channels,duration",
                                   "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout
            self.assertIn("ac3,6", info)
            self.assertIn("aac,2", info)


if __name__ == "__main__":
    unittest.main()
