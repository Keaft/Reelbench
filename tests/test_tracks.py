import unittest

from reelbench import tracks
from reelbench.probe import Track
from reelbench.profile import Profile
from reelbench.render import default_audio_outputs


def T(id, type, codec, lang="en", name="", ch=0, codec_id=""):
    return Track(id=id, type=type, codec=codec, language=lang, name=name, channels=ch,
                 codec_id=codec_id, width=720 if type == "video" else 0,
                 height=480 if type == "video" else 0)


def view(plan):
    return [(t["id"], t["keep"], t["name"], t["default"]) for t in plan["tracks"]]


class HouseRules(unittest.TestCase):
    def test_screenshot_1_dvd_stereo_episode(self):
        # HEVC, AC-3 2ch, AAC 2ch "Stereo", SubRip
        src = [T(0, "video", "HEVC/H.265/MPEG-H", "und"),
               T(1, "audio", "AC-3", ch=2), T(2, "audio", "AAC", name="Stereo", ch=2),
               T(3, "subtitles", "SubRip/SRT", codec_id="S_TEXT/UTF8")]
        plan = tracks.default_plan(src)
        self.assertEqual(view(plan), [
            (0, True, "", True),
            (1, False, "", False),          # 2-channel AC-3 duplicate dropped
            (2, True, "Stereo", True),      # AAC stereo is the default
            (3, True, "", False),
        ])
        self.assertFalse(plan["tags"])
        self.assertTrue(plan["chapters"])

    def test_screenshot_2_bluray_two_sets(self):
        # AC-3 5.1 / AAC pairs x3 (HandBrake 'all tracks'), PGS
        src = [T(0, "video", "HEVC/H.265/MPEG-H", "und"),
               T(1, "audio", "AC-3", name="Surround 5.1", ch=6),
               T(2, "audio", "AAC", name="Surround 5.1", ch=2),
               T(3, "audio", "AC-3", name="Surround 5.1", ch=6),
               T(4, "audio", "AAC", name="Surround 5.1", ch=2),
               T(5, "audio", "AC-3", ch=6), T(6, "audio", "AAC", ch=2),
               T(7, "subtitles", "HDMV PGS", codec_id="S_HDMV/PGS")]
        plan = tracks.default_plan(src)
        self.assertEqual(view(plan), [
            (0, True, "", True),
            (1, True, "Surround 5.1", True),
            (2, True, "Stereo", False),     # renamed from "Surround 5.1"
            (3, False, "Surround 5.1", False),
            (4, False, "Surround 5.1", False),
            (5, False, "", False),
            (6, False, "", False),
            (7, True, "", False),
        ])

    def test_subtitle_format_preference_and_language(self):
        src = [T(0, "video", "h264", "und"), T(1, "audio", "AAC", ch=2),
               T(2, "subtitles", "VobSub", codec_id="S_VOBSUB"),
               T(3, "subtitles", "SubRip/SRT", codec_id="S_TEXT/UTF8"),
               T(4, "subtitles", "HDMV PGS", codec_id="S_HDMV/PGS"),
               T(5, "subtitles", "HDMV PGS", lang="fr", codec_id="S_HDMV/PGS")]
        keep = [t["id"] for t in tracks.kept(tracks.default_plan(src), "subtitles")]
        self.assertEqual(keep, [4])
        src2 = [t for t in src if t.id != 4]
        keep2 = [t["id"] for t in tracks.kept(tracks.default_plan(src2), "subtitles")]
        self.assertEqual(keep2, [3])

    def test_commentary_and_foreign_audio_dropped(self):
        src = [T(0, "video", "h264", "und"),
               T(1, "audio", "AC-3", lang="fr", ch=6),
               T(2, "audio", "AC-3", name="Director's Commentary", ch=2),
               T(3, "audio", "AC-3", ch=6), T(4, "audio", "AAC", ch=2)]
        self.assertEqual([t["id"] for t in tracks.kept(tracks.default_plan(src), "audio")], [3, 4])

    def test_adapt_plan_same_layout_only(self):
        a = [T(0, "video", "h264", "und"), T(1, "audio", "AAC", ch=2)]
        plan = tracks.default_plan(a)
        plan["tracks"][1]["name"] = "My name"
        self.assertEqual(tracks.adapt_plan(plan, a)["tracks"][1]["name"], "My name")
        self.assertIsNone(tracks.adapt_plan(plan, a + [T(2, "audio", "AAC", ch=2)]))

    def test_mkvmerge_args(self):
        src = [T(0, "video", "h264", "und"), T(1, "audio", "AC-3", ch=2),
               T(2, "audio", "AAC", ch=2), T(3, "subtitles", "SubRip/SRT", codec_id="S_TEXT/UTF8")]
        args = tracks.mkvmerge_input_args(tracks.default_plan(src), tracks.ids_by_type(src))
        s = " ".join(args)
        self.assertIn("--audio-tracks 2", s)
        self.assertIn("--no-global-tags --no-track-tags", s)
        self.assertIn("--track-name 2:Stereo", s)
        self.assertIn("--default-track-flag 2:yes", s)


class RenderAudio(unittest.TestCase):
    def test_surround_source(self):
        outs = default_audio_outputs([T(1, "audio", "DTS", ch=6)], Profile())
        self.assertEqual([(o["encoder"], o["channels"], o["name"], o["default"]) for o in outs],
                         [("ac3", 6, "Surround 5.1", True), ("aac", 2, "Stereo", False)])

    def test_stereo_source_skips_ac3(self):
        outs = default_audio_outputs([T(1, "audio", "AC-3", ch=2)], Profile())
        self.assertEqual([(o["encoder"], o["channels"], o["name"], o["default"]) for o in outs],
                         [("aac", 2, "Stereo", True)])


if __name__ == "__main__":
    unittest.main()
