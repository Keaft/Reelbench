import io, os, tarfile, tempfile, unittest
from unittest import mock

from reelbench import ffget


def fake_tar():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for n in ("ffmpeg", "ffprobe", "other"):
            data = b"#!/bin/sh\necho ' V..... libx265 encoder'\n"
            ti = tarfile.TarInfo(f"ffmpeg-7-static/{n}"); ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


class FfgetTests(unittest.TestCase):
    def test_fetch_unpacks_into_managed_dir(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}):
            self.assertTrue(ffget.fetch("http://x/ffmpeg.tar.gz", opener=lambda u: fake_tar()), ffget.status)
            self.assertTrue(ffget.managed("ffmpeg") and ffget.managed("ffprobe"))
            self.assertFalse((ffget.bin_dir() / "other").exists())

    def test_bad_download_reports_error(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}):
            self.assertFalse(ffget.fetch("http://x/a.tar.gz", opener=lambda u: b"junk"))
            self.assertEqual(ffget.status["state"], "error")
            self.assertIsNone(ffget.managed("ffmpeg"))
