"""Writing chapter files in Matroska XML format (what mkvpropedit/mkvmerge read)."""

from xml.sax.saxutils import escape

from .timecode import fmt_mkv


def to_xml(chapters, language="eng"):
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE Chapters SYSTEM "matroskachapters.dtd">',
        "<Chapters>",
        "  <EditionEntry>",
    ]
    for c in chapters:
        lines += [
            "    <ChapterAtom>",
            f"      <ChapterTimeStart>{fmt_mkv(c.time)}</ChapterTimeStart>",
            "      <ChapterDisplay>",
            f"        <ChapterString>{escape(c.title)}</ChapterString>",
            f"        <ChapterLanguage>{escape(language)}</ChapterLanguage>",
            "      </ChapterDisplay>",
            "    </ChapterAtom>",
        ]
    lines += ["  </EditionEntry>", "</Chapters>", ""]
    return "\n".join(lines)


def write_xml(chapters, path, language="eng"):
    path.write_text(to_xml(chapters, language), encoding="utf-8")
    return path
