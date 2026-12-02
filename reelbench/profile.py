"""Encode settings, read from a HandBrake preset export (.json).

Only the settings that matter for these presets are translated:
video encoder / speed preset / RF quality / framerate mode, deinterlace,
crop mode, the audio encoder list, and the audio/subtitle language lists.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

_VIDEO = {
    "x265": ("libx265", None),
    "x265_10bit": ("libx265", "yuv420p10le"),
    "x264": ("libx264", None),
    "x264_10bit": ("libx264", "yuv420p10le"),
}
_AUDIO = {"ac3": "ac3", "eac3": "eac3", "av_aac": "aac", "ca_aac": "aac",
          "fdk_aac": "aac", "opus": "libopus", "mp3": "libmp3lame", "flac16": "flac",
          "flac24": "flac"}
_MIXDOWN = {"mono": 1, "stereo": 2, "dpl1": 2, "dpl2": 2, "5point1": 6,
            "6point1": 7, "7point1": 8, "none": 0}


@dataclass
class AudioOut:
    encoder: str      # ffmpeg encoder name
    bitrate: int      # kbit/s
    max_channels: int  # 0 = same as source

    def describe(self):
        ch = {1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}.get(self.max_channels, f"{self.max_channels}ch")
        return f"{self.encoder} {self.bitrate}k {'source ch' if not self.max_channels else 'up to ' + ch}"


@dataclass
class Profile:
    name: str = "Built-in x265 Slow RF20"
    video_encoder: str = "libx265"
    pix_fmt: str = None
    speed: str = "slow"
    quality: float = 20.0
    tune: str = ""
    fps_mode: str = "vfr"          # 'cfr' | 'vfr'
    deinterlace: bool = True       # HandBrake 'decomb' ~ deinterlace only frames flagged interlaced
    crop_mode: str = "none"        # 'auto' | 'none' | 'custom'
    crop: tuple = (0, 0, 0, 0)     # top, bottom, left, right (custom)
    audio: list = field(default_factory=lambda: [
        AudioOut("ac3", 448, 6),
        AudioOut("aac", 192, 2),
    ])
    audio_languages: list = field(default_factory=lambda: ["eng"])
    subtitle_languages: list = field(default_factory=lambda: ["eng"])

    def describe(self):
        bits = [f"{self.video_encoder} {self.speed} RF{self.quality:g}", self.fps_mode.upper()]
        if self.pix_fmt:
            bits.append(self.pix_fmt)
        bits.append("deinterlace" if self.deinterlace else "no deinterlace")
        bits.append(f"crop {self.crop_mode}")
        return ", ".join(bits)


def from_handbrake(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    presets = data.get("PresetList") or [data]
    p = presets[0]
    if p.get("ChildrenArray"):
        p = p["ChildrenArray"][0]

    prof = Profile(name=p.get("PresetName", Path(path).stem))

    enc = p.get("VideoEncoder", "x265")
    if enc not in _VIDEO:
        raise ValueError(f"Video encoder '{enc}' in {path} isn't supported yet.")
    prof.video_encoder, prof.pix_fmt = _VIDEO[enc]
    prof.speed = p.get("VideoPreset") or "medium"
    prof.tune = p.get("VideoTune") or ""
    if p.get("VideoQualityType", 2) != 2:
        raise ValueError("Only constant-quality (RF) presets are supported.")
    prof.quality = float(p.get("VideoQualitySlider", 20))
    prof.fps_mode = "cfr" if p.get("VideoFramerateMode") == "cfr" else "vfr"

    prof.deinterlace = p.get("PictureDeinterlaceFilter", "off") not in ("off", "", None)

    mode = p.get("PictureCropMode", 0)
    if mode in (0, 1):
        prof.crop_mode = "auto"
    elif mode == 3:
        prof.crop_mode = "custom"
        prof.crop = (p.get("PictureTopCrop", 0), p.get("PictureBottomCrop", 0),
                     p.get("PictureLeftCrop", 0), p.get("PictureRightCrop", 0))
    else:
        prof.crop_mode = "none"

    audio = []
    for a in p.get("AudioList", []):
        enc = a.get("AudioEncoder", "av_aac")
        if enc.startswith("copy"):
            # Can't stream-copy audio that is being cut; re-encode instead.
            audio.append(AudioOut("ac3", 640, 6))
            continue
        if enc not in _AUDIO:
            raise ValueError(f"Audio encoder '{enc}' isn't supported yet.")
        audio.append(AudioOut(_AUDIO[enc], int(a.get("AudioBitrate") or 160),
                              _MIXDOWN.get(a.get("AudioMixdown", "none"), 0)))
    if audio:
        prof.audio = audio

    prof.audio_languages = [l for l in p.get("AudioLanguageList", []) if l != "any"]
    prof.subtitle_languages = [l for l in p.get("SubtitleLanguageList", []) if l != "any"]
    return prof
