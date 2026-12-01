"""Build games/universities/schools.json from the MOE directory and Wikidata coordinates.

Usage (from the project root):
    python3.11 tools/build_universities.py

Inputs:
    data/raw/moe_u1_114.csv            MOE 114 school year directory (stats.moe.gov.tw u1_new.ods)
    data/raw/wikidata_higher_ed_tw.json Wikidata SPARQL result: Taiwan higher-ed items with P625
    data/coord_overrides.json          Coordinates for schools Wikidata does not cover
    data/university_aliases.json       Hand-picked nicknames
    games/universities/counties-10t.json County borders (taiwan-atlas), used to sanity-check points
"""

from __future__ import annotations

import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Running "python tools/build_universities.py" puts tools/ on the path, not the project root.
sys.path.insert(0, str(ROOT))

from textnorm import norm  # noqa: E402

MOE_CSV = ROOT / "data/raw/moe_u1_114.csv"
WIKIDATA_JSON = ROOT / "data/raw/wikidata_higher_ed_tw.json"
OVERRIDES_JSON = ROOT / "data/coord_overrides.json"
ALIASES_JSON = ROOT / "data/university_aliases.json"
COUNTIES_JSON = ROOT / "games/universities/counties-10t.json"
OUT_JSON = ROOT / "games/universities/schools.json"

# (suffix, category, extra alias suffixes added to the stem). Checked in order.
SUFFIX_RULES: list[tuple[str, str, tuple[str, ...]]] = [
    ("醫護管理專科學校", "junior", ("醫護", "護專")),
    ("健康管理專科學校", "junior", ("健康",)),
    ("護理專科學校", "junior", ("護專", "護理")),
    ("專科學校", "junior", ("專科",)),
    ("科技大學", "tech", ("科大", "科技")),
    ("技術學院", "tech", ("技術學院",)),
    ("大學", "university", ("",)),
    ("學院", "university", ("",)),
]
# Map label suffix for schools without a hand-picked nickname, e.g. 朝陽 -> 朝陽科大.
SHORT_SUFFIX = {"科技大學": "科大", "醫護管理專科學校": "護專", "健康管理專科學校": "護專", "護理專科學校": "護專"}
# Bare stems that are too generic to stand alone.
BLOCKED_ALIASES = {"臺灣", "臺北", "臺中", "臺南", "高雄", "國立"}


def categorize(name: str) -> tuple[str, str]:
    """Return (category, stem) for a full school name without 國立."""
    for suffix, category, _ in SUFFIX_RULES:
        if name.endswith(suffix):
            return category, name[: -len(suffix)]
    raise ValueError(f"cannot categorize {name!r}")


def derived_aliases(full_name: str) -> set[str]:
    """Aliases that follow from the full name alone."""
    name = norm(full_name).removeprefix("國立")
    aliases = {norm(full_name), name}
    for suffix, _, extras in SUFFIX_RULES:
        if name.endswith(suffix):
            stem = name[: -len(suffix)]
            for extra in extras:
                if len(stem + extra) >= 2:
                    aliases.add(stem + extra)
            if len(stem) >= 2:
                aliases.add(stem)
            break
    return aliases - BLOCKED_ALIASES


def build_alias_map(names: list[str], curated: dict[str, list[str]]) -> dict[str, list[str]]:
    """Map each school to its aliases; ambiguous derived aliases are dropped.

    Hand-picked aliases always win over derived ones, so "長庚" stays with
    長庚大學 even though 長庚科技大學 derives it too.
    """
    unknown = set(curated) - set(names)
    if unknown:
        raise ValueError(f"aliases for unknown schools: {sorted(unknown)}")
    curated_owner: dict[str, str] = {}
    for school, aliases in curated.items():
        for alias in map(norm, aliases):
            if curated_owner.setdefault(alias, school) != school:
                raise ValueError(f"alias {alias!r} is curated for two schools")

    owners: dict[str, set[str]] = defaultdict(set)
    for school in names:
        for alias in derived_aliases(school):
            owners[alias].add(school)

    result: dict[str, list[str]] = {}
    for school in names:
        keep = {norm(a) for a in curated.get(school, [])}
        for alias in derived_aliases(school):
            if alias in curated_owner:
                if curated_owner[alias] == school:
                    keep.add(alias)
            elif len(owners[alias]) == 1:
                keep.add(alias)
        result[school] = sorted(keep, key=lambda a: (len(a), a))
    return result


def wikidata_coords(path: Path) -> dict[str, tuple[float, float]]:
    """Label -> (lat, lon) for labels that belong to exactly one Wikidata item."""
    items: dict[str, dict[str, tuple[float, float]]] = defaultdict(dict)
    for row in json.loads(path.read_text(encoding="utf-8"))["results"]["bindings"]:
        if "zh" not in row:
            continue
        match = re.match(r"Point\(([-\d.]+) ([-\d.]+)\)", row["coord"]["value"])
        if not match:
            continue
        qid = row["item"]["value"].rsplit("/", 1)[1]
        items[norm(row["zh"]["value"])][qid] = (float(match[2]), float(match[1]))
    return {label: next(iter(q.values())) for label, q in items.items() if len(q) == 1}


def load_counties(path: Path) -> dict[str, list[list[list[tuple[float, float]]]]]:
    """County name -> polygons (each a list of rings of (lon, lat)) decoded from TopoJSON."""
    topo = json.loads(path.read_text(encoding="utf-8"))
    (sx, sy), (tx, ty) = topo["transform"]["scale"], topo["transform"]["translate"]
    arcs = []
    for arc in topo["arcs"]:
        x = y = 0
        points = []
        for dx, dy in arc:
            x, y = x + dx, y + dy
            points.append((x * sx + tx, y * sy + ty))
        arcs.append(points)

    def ring(indexes: list[int]) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for i in indexes:
            pts = arcs[i] if i >= 0 else arcs[~i][::-1]
            out.extend(pts if not out else pts[1:])
        return out

    counties = {}
    for geom in topo["objects"]["counties"]["geometries"]:
        polys = geom["arcs"] if geom["type"] == "MultiPolygon" else [geom["arcs"]]
        counties[norm(geom["properties"]["COUNTYNAME"])] = [[ring(r) for r in poly] for poly in polys]
    return counties


def point_in_rings(lon: float, lat: float, rings: list[list[tuple[float, float]]]) -> bool:
    """Even-odd rule over all rings, so holes are handled."""
    inside = False
    for pts in rings:
        for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
            if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                inside = not inside
    return inside


def build() -> list[dict[str, object]]:
    rows = list(csv.reader(MOE_CSV.open(encoding="utf-8")))
    names = [r[1] for r in rows]
    curated = {k: v for k, v in json.loads(ALIASES_JSON.read_text(encoding="utf-8")).items() if not k.startswith("_")}
    aliases = build_alias_map(names, curated)
    coords = wikidata_coords(WIKIDATA_JSON)
    overrides = json.loads(OVERRIDES_JSON.read_text(encoding="utf-8"))
    counties = load_counties(COUNTIES_JSON)

    schools = []
    problems = []
    for code, name, _public, _county_code, county, address, *_ in rows:
        category, stem = categorize(name.removeprefix("國立"))
        if name in overrides:
            lat, lon = overrides[name]["lat"], overrides[name]["lon"]
        else:
            found = coords.get(norm(name)) or coords.get(norm(name).removeprefix("國立"))
            if found is None:
                problems.append(f"{name}: no coordinates")
                continue
            lat, lon = found
        county = norm(county)
        if not any(point_in_rings(lon, lat, poly) for poly in counties[county]):
            problems.append(f"{name}: ({lat}, {lon}) is not inside {county} ({address})")
        curated_first = [norm(a) for a in curated.get(name, [])]
        if curated_first:
            short = curated_first[0]
        else:
            suffix = next((s for s in SHORT_SUFFIX if name.endswith(s)), "")
            short = stem + SHORT_SUFFIX.get(suffix, "") if len(stem) >= 2 else name
        schools.append({
            "id": code,
            "name": name,
            "short": short,
            "category": category,
            "county": county,
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "aliases": aliases[name],
        })
    if problems:
        raise SystemExit("build failed:\n  " + "\n  ".join(problems))
    return schools


def main() -> None:
    schools = build()
    OUT_JSON.write_text(json.dumps(schools, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    counts = defaultdict(int)
    for s in schools:
        counts[s["category"]] += 1
    print(f"wrote {len(schools)} schools to {OUT_JSON.relative_to(ROOT)}: {dict(counts)}", file=sys.stderr)


if __name__ == "__main__":
    main()
