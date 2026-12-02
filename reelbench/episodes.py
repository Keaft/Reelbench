"""TV episode lookup (TVmaze), pairing suggestions, and Jellyfin naming.

TVmaze needs no API key. Its numbering is the aired order, which is what
Jellyfin's default TMDB metadata uses for most shows.
"""

import html
import json
import re
import statistics
import urllib.parse
import urllib.request

API = "https://api.tvmaze.com"


class Lookup:
    """TVmaze client with an optional cache (any object with get(key)/put(key, value))."""

    def __init__(self, cache=None, fetch=None):
        self.cache = cache
        self._fetch = fetch or self._http

    @staticmethod
    def _http(url):
        req = urllib.request.Request(url, headers={"User-Agent": "Reelbench/0.3"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))

    def _get(self, url, max_age_days=7):
        if self.cache:
            hit = self.cache.get(url, max_age_days)
            if hit is not None:
                return hit
        data = self._fetch(url)
        if self.cache:
            self.cache.put(url, data)
        return data

    def search(self, query):
        data = self._get(f"{API}/search/shows?q={urllib.parse.quote(query)}", max_age_days=1)
        out = []
        for item in data:
            s = item.get("show", {})
            out.append({
                "id": s.get("id"),
                "name": s.get("name", ""),
                "year": (s.get("premiered") or "")[:4],
                "network": ((s.get("network") or s.get("webChannel") or {}).get("name") or ""),
                "image": (s.get("image") or {}).get("medium"),
                "summary": _plain(s.get("summary")),
            })
        return out

    def show(self, show_id):
        s = self._get(f"{API}/shows/{int(show_id)}")
        return {"id": s.get("id"), "name": s.get("name", ""),
                "year": (s.get("premiered") or "")[:4],
                "runtime": s.get("averageRuntime") or s.get("runtime"),
                "image": (s.get("image") or {}).get("medium")}

    def episodes(self, show_id):
        data = self._get(f"{API}/shows/{int(show_id)}/episodes?specials=1")
        return normalize_episodes(data)


def _plain(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def normalize_episodes(data):
    eps, specials = [], []
    for e in data:
        ep = {
            "id": e.get("id"),
            "season": e.get("season") or 0,
            "number": e.get("number"),
            "name": e.get("name") or "",
            "runtime": e.get("runtime"),
            "airdate": e.get("airdate") or "",
            "summary": _plain(e.get("summary")),
            "image": (e.get("image") or {}).get("medium"),
        }
        if ep["number"] is None or e.get("type") in ("significant_special", "insignificant_special"):
            specials.append(ep)
        else:
            eps.append(ep)
    # Specials go to Season 0, numbered by air date (check against TVDB/TMDB if it matters).
    specials.sort(key=lambda e: (e["airdate"], e["id"]))
    for n, ep in enumerate(specials, start=1):
        ep["season"], ep["number"], ep["special"] = 0, n, True
    eps.sort(key=lambda e: (e["season"], e["number"]))
    return eps + specials


# ----------------------------------------------------------------------
# Suggestions
# ----------------------------------------------------------------------

def suggest(files, episodes, used_ids=(), start_id=None):
    """Propose a pairing.

    files: list of {"path", "duration"} in disc order (title_t00, t01, ...).
    episodes: normalized episode list.
    used_ids: episode IDs already done (earlier discs), skipped unless start_id says otherwise.
    Returns {path: {"episodes": [ids], "kind": "episode"|"double"|"extra"|"playall", "why": str}}.
    """
    regular = [e for e in episodes if not e.get("special")]
    if start_id is not None:
        idx = next((i for i, e in enumerate(regular) if e["id"] == start_id), 0)
    else:
        idx = next((i for i, e in enumerate(regular) if e["id"] not in set(used_ids)), len(regular))

    unit = typical_duration(files, regular[idx:idx + len(files)] or regular)
    out = {}
    for f in files:
        d = f.get("duration") or 0
        r = d / unit if unit else 1
        if r < 0.6:
            out[f["path"]] = {"episodes": [], "kind": "extra",
                              "why": f"{_mins(d)} - much shorter than an episode (~{_mins(unit)})"}
            continue
        if r > 2.5:
            out[f["path"]] = {"episodes": [], "kind": "playall",
                              "why": f"{_mins(d)} - about {r:.0f} episodes long; probably 'Play All'"}
            continue
        count = 2 if r > 1.6 else 1
        chosen = regular[idx:idx + count]
        idx += len(chosen)
        if not chosen:
            out[f["path"]] = {"episodes": [], "kind": "extra", "why": "no episodes left"}
            continue
        kind = "double" if count == 2 else "episode"
        why = f"{_mins(d)}, next in order"
        if count == 2:
            why = f"{_mins(d)} - about two episodes long"
        out[f["path"]] = {"episodes": [e["id"] for e in chosen], "kind": kind, "why": why}
    return out


def typical_duration(files, episodes):
    """Typical real episode length in seconds for this batch."""
    nominal = [e["runtime"] * 60 for e in episodes if e.get("runtime")]
    nom = statistics.median(nominal) if nominal else None
    durs = [f["duration"] for f in files if f.get("duration")]
    if nom:
        # Broadcast runtimes include ads: a "30 min" slot is ~22 min on disc.
        plausible = [d for d in durs if 0.55 * nom <= d <= 1.25 * nom]
        if plausible:
            return statistics.median(plausible)
        return nom * 0.8
    return statistics.median(durs) if durs else 0


def _mins(seconds):
    return f"{seconds / 60:.0f} min"


# ----------------------------------------------------------------------
# Naming (Jellyfin)
# ----------------------------------------------------------------------

_BAD = re.compile(r'[<>"|*]')


def clean_name(text):
    text = text.replace(":", " -").replace("?", "").replace("/", "-").replace("\\", "-")
    text = _BAD.sub("", text)
    text = re.sub(r"\s+", " ", text).strip().rstrip(".")
    return text


def series_folder(show_name, year):
    name = clean_name(show_name)
    return f"{name} ({year})" if year else name


def episode_relpath(show_name, year, eps):
    """'Show (2001)/Season 01/Show S01E02 - Title.mkv'. eps: one or more consecutive episodes."""
    eps = sorted(eps, key=lambda e: (e["season"], e["number"]))
    first, last = eps[0], eps[-1]
    s = first["season"]
    code = f"S{s:02d}E{first['number']:02d}"
    if len(eps) > 1:
        code += f"-E{last['number']:02d}"
    titles = [e["name"] for e in eps if e.get("name")]
    if len(titles) > 1 and len(set(_strip_part(t) for t in titles)) == 1:
        title = _strip_part(titles[0])
    else:
        title = " + ".join(titles)
    show = clean_name(show_name)
    fname = f"{show} {code}" + (f" - {clean_name(title)}" if title else "") + ".mkv"
    return f"{series_folder(show_name, year)}/Season {s:02d}/{fname}"


def episode_title(eps):
    eps = sorted(eps, key=lambda e: (e["season"], e["number"]))
    return " + ".join(e["name"] for e in eps if e.get("name"))


def _strip_part(title):
    return re.sub(r"\s*\((part\s*)?\d+\)\s*$|\s*,?\s*part\s*\d+\s*$", "", title, flags=re.I)


def validate(assignments, episodes):
    """Find problems in a pairing: episodes used twice, non-consecutive multi-episodes."""
    by_id = {e["id"]: e for e in episodes}
    seen, problems = {}, []
    for path, a in assignments.items():
        ids = a.get("episodes", [])
        for eid in ids:
            if eid in seen:
                problems.append({"path": path, "msg": f"{_code(by_id.get(eid))} is also assigned to "
                                                      f"{seen[eid].rsplit('/', 1)[-1]}"})
            seen[eid] = path
        eps = sorted((by_id[i] for i in ids if i in by_id), key=lambda e: (e["season"], e["number"]))
        for a_, b_ in zip(eps, eps[1:]):
            if a_["season"] != b_["season"] or b_["number"] != a_["number"] + 1:
                problems.append({"path": path, "msg": "multi-episode files must be consecutive "
                                                      "episodes of one season"})
                break
    return problems


def _code(e):
    return f"S{e['season']:02d}E{e['number']:02d}" if e else "?"
