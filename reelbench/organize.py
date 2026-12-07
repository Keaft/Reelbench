"""Tidy a messy rip folder into Movies/ and Shows/ (only when the user asks, with a preview and undo).

Only whole title folders (and loose files, which get a folder of their own) are moved, within the
watched folder.  Nothing is ever overwritten or deleted.
"""
import shutil
from pathlib import Path

DEST = {"movie": "Movies", "show": "Shows"}


def plan_moves(root, groups):
    """-> {'moves': [...], 'skipped': [...]} for groups whose kind is movie or show."""
    root = Path(root).resolve()
    moves, skipped, taken = [], [], set()

    def add(src, dst, g, what):
        if dst in taken or dst.exists():
            skipped.append({"src": str(src), "dst": str(dst), "title": g.title,
                            "reason": "something with that name is already there"})
            return
        taken.add(dst)
        moves.append({"src": str(src), "dst": str(dst), "title": g.title, "kind": g.kind, "what": what})

    for g in groups:
        if g.kind not in DEST:
            continue
        base = root / DEST[g.kind]
        for unit in g.units:
            u = Path(unit)
            if u.parent == base or u == root:
                continue                                   # already in the right place
            add(u, base / u.name, g, "folder")
        if g.loose_files:
            folder = base / g.title
            for f in g.loose_files:
                src = Path(f)
                if src.parent != folder:
                    add(src, folder / src.name, g, "file")
    return {"moves": moves, "skipped": skipped}


def apply_moves(moves):
    items = []
    for m in moves:
        src, dst = Path(m["src"]), Path(m["dst"])
        item = {"src": str(src), "dst": str(dst), "ok": False}
        try:
            if not src.exists():
                raise FileNotFoundError("it has already gone")
            if dst.exists():
                raise FileExistsError("something with that name is already there")
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            item["ok"] = True
        except OSError as e:
            item["error"] = str(e)
        items.append(item)
    return items


def undo_moves(items):
    log = []
    for item in reversed(items):
        if not item.get("ok"):
            continue
        src, dst = Path(item["src"]), Path(item["dst"])
        if dst.exists() and not src.exists():
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), str(src))
            log.append(f"Moved {src.name} back")
            try:
                dst.parent.rmdir()          # a folder we made for loose files, if now empty
            except OSError:
                pass
        else:
            log.append(f"Left {dst.name}: {'its old place is taken' if src.exists() else 'it is gone'}")
    return log
