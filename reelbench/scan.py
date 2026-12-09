"""Scan a rip folder tree (ARM output plus your own renames) into titles.

ARM and manual work leave messy trees.  This module turns them into *groups*:
one movie or show, possibly spread over several folders (one per disc), with
every video file given a role so the UI can pre-select the right ones.

Layouts it understands (all seen in real trees):

  Movies/The-Ten-Commandments (1956)/...            ARM folder, dashes for spaces
  Movies/The Ten Commandments (1956) New edit/...   a later manual attempt, same title
  Shows/Sherlock Holmes (1964)/Sherlock-Holmes (2009)_179511825201/...
        you renamed the parent; ARM's per-disc folders (timestamp suffix) sit below
  Shows/Horton Hears a Who (1970)/Horton Hears a Who (1970).mkv + extras/*.mkv
        ARM put one "main feature" at the top and the rest in extras/

Nothing here touches the files: it only looks at names and sizes, so scanning
a big library is instant.  Durations come later from ffprobe on demand.
"""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

VIDEO_EXT = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".mpg", ".mpeg", ".wmv"}
SIDECAR_EXT = {".srt", ".sup", ".idx", ".sub", ".ass", ".ssa", ".xml", ".txt", ".jpg", ".jpeg", ".png"}

# ARM appends a long number to a folder when the same title was ripped again.
_TS_SUFFIX = re.compile(r"[_ ]\d{9,}$")
# "B1_t00", "D1_t01": disc tag + title index ARM/MakeMKV put in the file name.
_TITLE_TAG = re.compile(r"(?:^|[-_ ])([A-Za-z]\d)_t(\d+)(?=\D|$)")
_TITLE_ONLY = re.compile(r"(?:^|[-_ ])t(\d{2,3})(?=\D|$)")
_YEAR = re.compile(r"\((\d{4})(?:\s*[–-]\s*(\d{4})?)?\)")
_DISC = re.compile(r"\b(?:disc|disk|cd|dvd)[\s._-]*(\d+)\b", re.I)
_EDIT = re.compile(r"(?:[\s._-]|^)(edit(?:ed)?|cut|joined|combined|fixed)(?:[\s._)-]|$)", re.I)
_COPY = re.compile(r"\s*\(\d+\)$")

CATEGORY_KIND = (("show", "show"), ("tv", "show"), ("series", "show"),
                 ("movie", "movie"), ("film", "movie"))
SKIP_DIRS = {"handbrake_presets", "completed", "@eadir", ".reelbench"}


def norm_title(name):
    """'The-Ten-Commandments (1956)_1795118' -> ('the ten commandments', 1956)"""
    name = _TS_SUFFIX.sub("", name)
    m = _YEAR.search(name)
    year = int(m.group(1)) if m else None
    base = name[:m.start()] if m else name
    base = re.sub(r"[-_.]+", " ", base)
    base = re.sub(r"[^\w\s']", "", base.casefold())
    return re.sub(r"\s+", " ", base).strip(), year


def loose_title(stem):
    """Title for a loose file: 'The-Ten-Commandments Disc 1 (1956)_edit' -> 'The Ten Commandments (1956)'."""
    name = _DISC.sub(" ", stem)
    name = _EDIT.sub(" ", name)
    name = re.sub(r"\s*\(\d{1,2}\)$", "", name)
    return display_title(re.sub(r"\s+", " ", name).strip())


def display_title(name):
    """Readable 'Title (Year)': drops ARM's timestamp suffix and anything after the year
    (' New edit'), and turns dashes into spaces when the name has no spaces."""
    name = _TS_SUFFIX.sub("", name).replace("_", " ")
    m = _YEAR.search(name)
    if m:
        base, tail = name[:m.start()].strip(), m.group(0)
    else:
        base, tail = name.strip(), ""
    if " " not in base:
        base = re.sub(r"-+", " ", base)
    return re.sub(r"\s+", " ", f"{base} {tail}".strip())


@dataclass
class VideoFile:
    path: str
    size: int
    role: str            # rip | main | extra | edit | other
    folder: str          # rip-folder path this file belongs to
    title_index: int = None
    disc_tag: str = None
    disc: int = None     # from "Disc 2" in the name
    note: str = ""

    def to_dict(self):
        return dict(self.__dict__)


@dataclass
class RipFolder:
    path: str
    name: str
    files: list = field(default_factory=list)
    sidecars: list = field(default_factory=list)
    mtime: float = 0.0
    disc_no: int = None          # set by the user: which disc this rip is


    @property
    def ripped(self):
        """ARM appends the job's start time (epoch seconds + 2-3 digits) to repeat folders: when this rip began.
        The first rip of a name has no suffix, so it is None (and counts as the earliest)."""
        m = re.search(r"[_ ](\d{10})\d{0,3}$", self.name)
        return int(m.group(1)) if m else None

    def to_dict(self):
        return {"path": self.path, "name": self.name, "mtime": self.mtime, "ripped": self.ripped, "disc_no": self.disc_no,
                "files": [f.to_dict() for f in self.files], "sidecars": self.sidecars}


def order_folders(folders):
    """Folders in disc order: typed disc numbers are used as given; the rest follow the order they were
    ripped (ARM's start-time stamp) and count 1, 2, 3... in that order."""
    plain = sorted(folders, key=lambda f: (f.ripped or 0, f.name))
    eff = {id(f): (f.disc_no or i + 1, f.disc_no is not None) for i, f in enumerate(plain)}
    return sorted(plain, key=lambda f: eff[id(f)])


@dataclass
class Group:
    title: str
    year: int
    kind: str                                # movie | show | unknown
    category: str
    folders: list = field(default_factory=list)
    hints: list = field(default_factory=list)
    units: list = field(default_factory=list)         # folders that move as one piece when tidying
    loose_files: list = field(default_factory=list)   # video files sitting directly in a category folder

    @property
    def key(self):
        """Stable id for remembering your choices: normalised title + year."""
        t, y = norm_title(self.title)
        return f"{t}|{y or ''}"

    @property
    def files(self):
        return [f for fo in self.folders for f in fo.files]

    def candidates(self):
        """Files that look like source material, in suggested play order."""
        src = [f for f in self.files if f.role in ("rip", "main")]
        rank = {fo.path: i for i, fo in enumerate(order_folders(self.folders))}
        src.sort(key=lambda f: (f.disc is None, f.disc or 0, rank.get(f.folder, 0), f.disc_tag or "",
                                f.title_index or 0, f.path))
        return src

    def to_dict(self):
        fs = self.files
        return {"key": self.key, "title": self.title, "year": self.year, "kind": self.kind,
                "category": self.category, "hints": self.hints,
                "file_count": len([f for f in fs if f.role in ("rip", "main")]),
                "total_size": sum(f.size for f in fs),
                "folders": [f.to_dict() for f in self.folders],
                "candidates": [f.path for f in self.candidates()]}


def _is_video(p):
    return p.suffix.lower() in VIDEO_EXT


def _kind_from_category(name):
    low = name.casefold()
    for key, kind in CATEGORY_KIND:
        if key in low:
            return kind
    return "unknown"


def _kind_from_year(name):
    m = _YEAR.search(name)
    # "(1981–1989)" or "(1997–)" is a series span
    if m and re.search(r"\(\d{4}\s*[–-]", m.group(0)):
        return "show"
    return None


def _list(d):
    try:
        return sorted(os.scandir(d), key=lambda e: e.name.casefold())
    except OSError:
        return []


def _read_folder(path):
    """A folder 'owns' its direct videos and those in its extras/ subfolder."""
    folder = RipFolder(str(path), path.name, mtime=_mtime(path))
    clean, _ = norm_title(path.name)
    for e in _list(path):
        p = Path(e.path)
        if e.is_file():
            if _is_video(p):
                folder.files.append(_classify(p, folder.path, clean, in_extras=False))
            elif p.suffix.lower() in SIDECAR_EXT:
                folder.sidecars.append(p.name)
        elif e.is_dir() and e.name.casefold() in ("extras", "extra", "featurettes", "bonus"):
            for x in _list(p):
                xp = Path(x.path)
                if x.is_file() and _is_video(xp):
                    folder.files.append(_classify(xp, folder.path, clean, in_extras=True))
    return folder


def _mtime(p):
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _classify(p, folder, folder_clean, in_extras):
    try:
        size = p.stat().st_size
    except OSError:
        size = 0
    stem = p.stem
    vf = VideoFile(str(p), size, "other", folder)
    m = _TITLE_TAG.search(stem)
    if m:
        vf.disc_tag, vf.title_index = m.group(1).upper(), int(m.group(2))
    else:
        m2 = _TITLE_ONLY.search(stem)
        if m2:
            vf.title_index = int(m2.group(1))
    d = _DISC.search(stem)
    if d:
        vf.disc = int(d.group(1))

    if in_extras:
        vf.role = "extra"
        return vf
    if _EDIT.search(stem):
        vf.role = "edit"
        vf.note = "looks like a previous edit"
        return vf
    if vf.title_index is not None:
        vf.role = "rip"
        return vf
    # name matches the folder (ARM's "main feature" rename, or your own "Disc 1" rename)
    stem_clean, _ = norm_title(_COPY.sub("", stem))
    stem_clean = re.sub(r"\b(?:disc|disk)\s*\d+\b", "", stem_clean).strip()
    stem_clean = re.sub(r"\s+", " ", stem_clean)
    if stem_clean and (stem_clean == folder_clean or stem_clean.startswith(folder_clean)
                       or folder_clean.startswith(stem_clean)):
        vf.role = "main"
        vf.note = "named after the folder (ARM's main feature, or a rename)"
    return vf


def _has_videos(path):
    for e in _list(path):
        if e.is_file() and _is_video(Path(e.path)):
            return True
        if e.is_dir() and e.name.casefold() in ("extras", "extra", "featurettes", "bonus"):
            if any(x.is_file() and _is_video(Path(x.path)) for x in _list(e.path)):
                return True
    return False


def scan_category(cat_path, kind=None, only_loose=False):
    """Scan one category folder such as Movies/ or Shows/ into groups."""
    cat = Path(cat_path)
    kind = kind or _kind_from_category(cat.name)
    by_key = {}
    order = []

    def add(key, title, year, folder, parent_named, unit=None):
        g = by_key.get(key)
        if g is None:
            g = Group(title, year, kind, cat.name)
            by_key[key] = g
            order.append(key)
            if parent_named:
                g.hints.append("folder you organised; ARM's per-disc folders sit inside")
        g.folders.append(folder)
        if unit and unit not in g.units:
            g.units.append(unit)
        return g

    for e in ([] if only_loose else _list(cat)):
        if not e.is_dir() or e.name.startswith(".") or e.name.casefold() in SKIP_DIRS:
            continue
        p = Path(e.path)
        sub_rips = [Path(x.path) for x in _list(p)
                    if x.is_dir() and x.name.casefold() not in ("extras", "extra", "featurettes", "bonus")
                    and _has_videos(Path(x.path))]
        own = _has_videos(p)
        if sub_rips:
            # parent holds ARM's per-disc folders: the parent is the group
            title, year = norm_title(p.name)
            key = ("dir", str(p))
            if own:
                add(key, display_title(p.name), year, _read_folder(p), True, unit=str(p))
            for sp in sub_rips:
                add(key, display_title(p.name), year, _read_folder(sp), True, unit=str(p))
        elif own:
            title, year = norm_title(p.name)
            key = (title, year) if year else ("dir", str(p))
            add(key, display_title(p.name), year, _read_folder(p), False, unit=str(p))

    # video files sitting directly in the category folder
    loose = {}
    for e in _list(cat):
        p = Path(e.path)
        if e.is_file() and _is_video(p) and not e.name.startswith("."):
            title = loose_title(p.stem)
            t, year = norm_title(title)
            loose.setdefault((t, year) if year else ("loose", t), (title, year, []))[2].append(p)
    for key, (title, year, files) in loose.items():
        rf = RipFolder(str(cat), "(files directly in " + cat.name + ")", mtime=_mtime(cat))
        t, _ = norm_title(title)
        for f in files:
            rf.files.append(_classify(f, str(cat), t, in_extras=False))
        g = add(key, title, year, rf, False)
        g.loose_files += [str(f) for f in files]

    groups = [by_key[k] for k in order]
    for g in groups:
        _finish(g, kind)
    return groups


def _finish(g, kind):
    if g.kind == "unknown":
        g.kind = _kind_from_year(g.title) or "unknown"
    g.folders = order_folders(g.folders)      # the disc numbers you gave, else the order they were ripped
    if len(g.folders) > 1:
        g.hints.append(f"{len(g.folders)} folders: separate discs, or repeat rips of the same disc")
    # same size in two folders is a strong sign of a duplicate rip
    seen = {}
    for f in g.files:
        if f.role in ("rip", "main") and f.size:
            seen.setdefault(f.size, []).append(f)
    for size, fs in seen.items():
        if len(fs) > 1 and len({x.folder for x in fs}) > 1:
            for x in fs:
                x.note = (x.note + "; " if x.note else "") + "same size as another file: duplicate rip?"
    if any(f.role == "edit" for f in g.files):
        g.hints.append("contains earlier edits; they are not offered as sources")
    _kind_hints(g)


_KIND_HINT_PREFIXES = ("ARM's 'main feature'", "several candidate files")


def _kind_hints(g):
    g.hints = [h for h in g.hints if not h.startswith(_KIND_HINT_PREFIXES)]
    if g.kind == "show" and any(f.role == "main" for f in g.files):
        g.hints.append("ARM's 'main feature' may just be one episode; it is listed with the rest")
    if g.kind == "movie" and len(g.candidates()) > 1:
        g.hints.append("several candidate files: likely discs of one movie, in the order shown")


def scan_root(root):
    """Scan every category folder directly inside root (Movies, Shows, ...)."""
    root = Path(root)
    out = []
    for e in _list(root):
        if e.is_dir() and not e.name.startswith(".") and e.name.casefold() not in SKIP_DIRS:
            kind = _kind_from_category(e.name)
            if kind != "unknown":
                out.extend(scan_category(e.path, kind))
    # no Movies/Shows layout: treat root itself as one category
    if not out:
        out = scan_category(root, "unknown")
    return out


# ----------------------------------------------------------------------
# The watched library: Movies/Shows when they exist, otherwise help sorting
# ----------------------------------------------------------------------

def _count_videos(path, cap=5000):
    n = 0
    for _, _, files in os.walk(path):
        n += sum(1 for f in files if Path(f).suffix.lower() in VIDEO_EXT)
        if n >= cap:
            break
    return n


def apply_rip_discs(groups, rip_discs):
    """Apply disc numbers the user typed for rip folders ({folder path: number})."""
    for g in groups:
        for fo in g.folders:
            n = (rip_discs or {}).get(fo.path)
            fo.disc_no = int(n) if n else None
        g.folders = order_folders(g.folders)


def scan_library_groups(root, kind_overrides=None, container_kinds=None, rip_discs=None):
    """-> (groups, meta).  kind_overrides: {group key: movie|show|ignore};
    container_kinds: {folder path: movie|show|mixed|ignore} for folders that aren't named Movies/Shows."""
    root = Path(root)
    kind_overrides = kind_overrides or {}
    container_kinds = container_kinds or {}
    children = [e for e in _list(root) if e.is_dir() and not e.name.startswith(".")
                and e.name.casefold() not in SKIP_DIRS]
    recognized = [e for e in children if _kind_from_category(e.name) != "unknown"]
    groups, containers = [], []

    def container(path, name, **kw):
        containers.append({"path": str(path), "name": name, "videos": _count_videos(path), **kw})

    if recognized:
        for e in children:
            k = _kind_from_category(e.name)
            if k != "unknown":
                groups += scan_category(e.path, k)
                continue
            ck = container_kinds.get(e.path)
            videos = _count_videos(e.path)
            if not videos:
                continue
            if ck in ("movie", "show"):
                groups += scan_category(e.path, ck)
            elif ck in ("mixed", None):
                groups += scan_category(e.path, "unknown")
            if ck != "ignore":
                containers.append({"path": e.path, "name": e.name, "videos": videos, "kind": ck, "is_root": False})
            else:
                containers.append({"path": e.path, "name": e.name, "videos": videos, "kind": "ignore", "is_root": False})
        groups += scan_category(root, "unknown", only_loose=True)      # loose files next to Movies/Shows
    else:
        ck = container_kinds.get(str(root))
        groups += scan_category(root, ck if ck in ("movie", "show") else "unknown")
        containers.append({"path": str(root), "name": root.name or str(root), "kind": ck, "is_root": True,
                           "videos": _count_videos(root)})

    apply_rip_discs(groups, rip_discs)
    out, ignored = [], 0
    for g in groups:
        ko = kind_overrides.get(g.key)
        if ko == "ignore":
            ignored += 1
            continue
        if ko in ("movie", "show"):
            g.kind = ko
            _kind_hints(g)
        out.append(g)

    undecided = [c for c in containers if c.get("kind") is None]
    meta = {"root": str(root), "recognized": bool(recognized), "containers": containers, "ignored": ignored,
            "needs_organizing": bool(undecided) or any(g.kind == "unknown" for g in out)}
    return out, meta


def library_signature(groups):
    import hashlib
    h = hashlib.md5()
    for g in sorted(groups, key=lambda g: g.key):
        h.update(g.key.encode())
        for f in g.files:
            h.update(f"{f.path}:{f.size}:{f.role}".encode())
    return h.hexdigest()[:12]


def scan_library(root, kind_overrides=None, container_kinds=None, rip_discs=None):
    groups, meta = scan_library_groups(root, kind_overrides, container_kinds, rip_discs)
    meta["groups"] = [g.to_dict() for g in groups]
    meta["sig"] = library_signature(groups)
    return meta
