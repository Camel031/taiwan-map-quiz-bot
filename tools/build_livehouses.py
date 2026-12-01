"""Build games/livehouses/livehouses.json from the reviewed live house list and the coordinates.

Usage (from the project root):
    python3.11 tools/build_livehouses.py

Inputs:
    data/review/livehouses.csv            Reviewed list (UTF-8 with BOM, "|" between aliases); only rows with keep == "Y"
    data/livehouse_coords.json            {id: {lat, lon, precision, source}} for every row of the list
    games/universities/counties-10t.json  County borders, used to check that each point lies in its city

Output, one JSON object:
    venues  one record per kept row, sorted by id:
            id, name, brand, branch ("" when the row has none), category, category_label, city, district,
            address, lat, lon, answers (normalized, no duplicates), hints (three texts)
    brands  {norm(brand): example} for each brand with two or more kept rows; the example is the shortest
            brand + branch written together (for example "LegacyMAX"), shown when a player types a bare brand

Answers of a row, in this order, all passed through textnorm.norm and de-duplicated: the name, each alias,
brand + branch written together, and the bare brand when the brand has only one kept row.

Derived answers: besides the explicit answers, each row gets short names derived from them (tools/aliases.py): a name
without words such as live house, bar, 展演空間 or 咖啡館, without a leading county or city, and the Chinese and the
Latin part of a mixed name (Revolver 左輪手槍 -> revolver, 左輪手槍). They come after the explicit answers. A derived
name is dropped when it is an explicit answer of another row, when two or more rows derive it, when it is the bare
brand of a chain with several branches, or when it would give away hint3; so it never takes an answer away.

Checks (every problem is listed before the build stops, and nothing is written):
    - A bare brand of two or more rows may not be an answer of any row.
    - An answer that belongs to two or more rows is removed from all of them and shown in the report. When it
      is the name of one of the rows, the build fails instead and names the row that repeats it.
    - Each row needs one answer whose original spelling Discord can carry: parse_guesses(text) must return
      exactly [text]. Answers removed as ambiguous do not count.
    - The coordinates must exist, have a precision of venue, area or city, and lie inside the row's city.
      An id in the coordinates file that the list does not have is a mistake too.
    - hint3 may not contain an answer of three or more characters (compared after norm).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
# Running "python tools/build_livehouses.py" puts tools/ on the path, not the project root.
sys.path.insert(0, str(ROOT))

from textnorm import norm  # noqa: E402
from tools.aliases import LIVEHOUSE_RULES, DerivedAliases, derive_aliases  # noqa: E402
from tools.build_festivals import (  # noqa: E402
    HIDDEN_CHARACTER,
    BuildError,
    _is_number,
    _is_typeable,
    _read_csv,
    _shown,
    _split_items,
)
from tools.build_universities import load_counties, point_in_rings  # noqa: E402

__all__ = ["BuildError", "BuildResult", "build", "build_with_report", "find_district", "main", "make_hints"]

LIVEHOUSES_CSV = ROOT / "data/review/livehouses.csv"
COORDS_JSON = ROOT / "data/livehouse_coords.json"
COUNTIES_JSON = ROOT / "games/universities/counties-10t.json"
OUT_JSON = ROOT / "games/livehouses/livehouses.json"

# The columns of the CSV that the build reads (the others are reviewer notes).
LIVEHOUSE_FIELDS = ("id", "name", "aliases", "brand", "branch", "category", "city", "address", "keep")

CATEGORY_LABELS: dict[str, str] = {
    "livehouse": "Live house",
    "large_venue": "大型演出場館",
    "arena": "體育館、巨蛋或展覽館",
    "bar": "有固定演出的酒吧或咖啡廳",
}
PRECISIONS = ("venue", "area", "city")
# hint3 may not contain an answer at least this long (shorter ones would match by accident).
MIN_LEAK_LENGTH = 3

Venue = dict[str, Any]
Row = dict[str, str]
# One to three characters and the suffix of a township, district or city (the lazy match keeps 中正區, not 中正區八).
_DISTRICT = re.compile(r"[^\d\s]{1,3}?[區鄉鎮市]")


@dataclass(frozen=True)
class BuildResult:
    venues: list[Venue]
    # Bare brand ("legacy") -> an example a player can type ("LegacyMAX"), for brands with two or more kept rows.
    brands: dict[str, str]
    # Answer shared by several rows -> their ids. The answer is removed from all of them.
    ambiguous: dict[str, list[str]]
    # How many derived answers were added to the records, and the derived answers dropped because of a collision
    # (answer -> ids of the rows that derived it).
    derived: int = 0
    derived_dropped: dict[str, list[str]] = field(default_factory=dict)


# --- hints -------------------------------------------------------------------------------


def find_district(address: str, city: str) -> str:
    """The first township or district after the city in the address ("中正區"), or "" when there is none."""
    text, prefix = address.strip(), city.replace("台", "臺")
    # 台 and 臺 take one character each, so positions in the converted text are positions in the original.
    if not prefix or not text.replace("台", "臺").startswith(prefix):
        return ""
    rest = text[len(prefix) :]
    match = _DISTRICT.match(rest)
    if match is None:
        return ""
    end = match.end()
    # A road, street, section or lane such as 新市路 only looks like a district.
    if rest[end : end + 1] in ("路", "街", "道", "段", "巷"):
        return ""
    # 新市區: the lazy match stops at 新市, but 區 right after a 市, 鎮 or 鄉 belongs to the same name.
    if rest[end - 1] in "市鎮鄉" and rest[end : end + 1] == "區":
        end += 1
    return rest[:end]


def make_hints(name: str, category_label: str, city: str, district: str, address: str) -> list[str]:
    """The three hints, in the order the game gives them: type and area, name length, address up to the number."""
    first, rest = name[0], name[1:]
    masked = first + "".join(ch if ch.isspace() else HIDDEN_CHARACTER for ch in rest)
    return [f"{category_label}，{city}{district}", masked, _address_hint(address)]


def _address_hint(address: str) -> str:
    """The address up to the first 號, without the reviewer's notes in brackets (「（門牌未查到）」)."""
    shown = re.sub(r"\s*[（(][^）)]*[）)]\s*", "", address).strip()
    end = shown.find("號")
    return shown if end < 0 else shown[: end + 1]


# --- reading the inputs ------------------------------------------------------------------


def _read_rows(path: Path, problems: list[str]) -> list[Row]:
    rows: list[Row] = []
    seen: set[str] = set()
    for row in _read_csv(path, LIVEHOUSE_FIELDS):
        if not row["id"]:
            problems.append(f"{path.name}: a row without an id (name {row['name']!r})")
        elif row["id"] in seen:
            problems.append(f"{row['id']}: appears more than once in {path.name}")
        else:
            seen.add(row["id"])
            rows.append(row)
    return rows


def _read_coords(path: Path, problems: list[str]) -> dict[str, Any] | None:
    """The coordinates file as a dict; when it cannot be used, add a problem naming the file and return None."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        problems.append(f"{path.name}: file not found ({path})")
        return None
    except UnicodeDecodeError as error:
        problems.append(f"{path.name}: is not valid UTF-8 ({error}); save the file as UTF-8")
        return None
    except json.JSONDecodeError as error:
        problems.append(f"{path.name}: is not valid JSON ({error})")
        return None
    if not isinstance(data, dict):
        problems.append(f"{path.name}: the top level must be a JSON object keyed by livehouse id")
        return None
    return data


# --- answers -----------------------------------------------------------------------------


def _answer_texts(row: Row, brand_rows: Counter[str]) -> dict[str, list[str]]:
    """Normalized answer -> the spellings it came from, in the order of the module docstring."""
    brand, branch = row["brand"], row["branch"]
    spellings = [row["name"], *_split_items(row["aliases"])]
    if brand and branch:
        spellings.append(f"{brand}{branch}")
    if brand and brand_rows[norm(brand)] == 1:
        spellings.append(brand)
    texts: dict[str, list[str]] = {}
    for text in spellings:
        key = norm(text)
        if key and text not in texts.setdefault(key, []):
            texts[key].append(text)
    return texts


def _derive(
    rows: list[Row], answers: dict[str, dict[str, list[str]]], explicit: dict[str, list[str]], brands: dict[str, str]
) -> DerivedAliases:
    """The derived answers of every row; the bare brand of a multi-branch chain and hint3 words never qualify."""
    sources = {rid: [text for spellings in texts.values() for text in spellings] for rid, texts in answers.items()}
    hint3 = {row["id"]: norm(_address_hint(row["address"])) for row in rows}
    return derive_aliases(
        sources,
        explicit,
        LIVEHOUSE_RULES,
        blocked=brands,
        skip=lambda rid, key: len(key) >= MIN_LEAK_LENGTH and key in hint3[rid],
    )


def _brand_examples(rows: list[Row]) -> dict[str, str]:
    """norm(brand) -> the shortest brand + branch, for each brand with two or more of the rows."""
    groups: dict[str, list[str]] = {}
    for row in rows:
        if row["brand"]:
            groups.setdefault(norm(row["brand"]), []).append(f"{row['brand']}{row['branch']}")
    return {key: min(examples, key=len) for key, examples in sorted(groups.items()) if len(examples) >= 2}


def _check_bare_brands(
    rows: list[Row], answers: dict[str, dict[str, list[str]]], brands: dict[str, str], problems: list[str]
) -> None:
    """A bare brand shared by two or more rows is no answer: report every row that has it as one."""
    for row in rows:
        for key, spellings in answers[row["id"]].items():
            if key in brands:
                problems.append(
                    f"{row['id']} {row['name']}: {', '.join(map(repr, spellings))} is the bare brand of a chain with "
                    f"several branches; players type brand + branch, for example {brands[key]!r}"
                )


def _name_collisions(
    answer: str, ids: list[str], names: dict[str, str], answers: dict[str, dict[str, list[str]]]
) -> list[str]:
    """Problems for a shared answer that is the name of at least one of the rows sharing it."""
    owners = [rid for rid in ids if norm(names[rid]) == answer]
    first = owners[0]
    found = [
        f"{rid} {names[rid]}: {', '.join(map(repr, answers[rid][answer]))} is the same answer as the name of "
        f"{first} {names[first]}; remove it from {rid}"
        for rid in ids
        if rid not in owners
    ]
    found.extend(
        f"{rid} {names[rid]}: the name is the same answer as the name of {first} {names[first]}; two rows "
        "cannot have the same name"
        for rid in owners[1:]
    )
    return found


def _remove_ambiguous(
    answers: dict[str, dict[str, list[str]]], names: dict[str, str], skip: set[str], problems: list[str]
) -> dict[str, list[str]]:
    """Drop every answer that belongs to two or more rows; return answer -> ids that had it.

    An answer that is one row's own name is not dropped (that would take its official name away): it is
    added to problems and left in place, and the build fails anyway. Answers in skip are reported elsewhere.
    """
    owners: dict[str, list[str]] = {}
    for rid, texts in answers.items():
        for answer in texts:
            if answer not in skip:
                owners.setdefault(answer, []).append(rid)
    ambiguous: dict[str, list[str]] = {}
    for answer, holders in sorted(owners.items()):
        if len(holders) < 2:
            continue
        ids = sorted(holders)
        if any(norm(names[rid]) == answer for rid in ids):
            problems.extend(_name_collisions(answer, ids, names, answers))
        else:
            ambiguous[answer] = ids
            for rid in ids:
                del answers[rid][answer]
    return ambiguous


# --- one live house ----------------------------------------------------------------------


def _check_coord(
    coord: Any, city: str, polygons: list[Any] | None, coords_name: str, errors: list[str]
) -> tuple[float, float]:
    if not (isinstance(coord, dict) and _is_number(coord.get("lat")) and _is_number(coord.get("lon"))):
        errors.append(f"no usable coordinates in {coords_name} (lat and lon must be numbers)")
        return 0.0, 0.0
    lat, lon = coord["lat"], coord["lon"]
    if coord.get("precision") not in PRECISIONS:
        errors.append(f"precision {coord.get('precision')!r} in {coords_name} is not one of: {', '.join(PRECISIONS)}")
    if polygons is not None and not any(point_in_rings(lon, lat, polygon) for polygon in polygons):
        errors.append(f"coordinates ({lat}, {lon}) are not inside {city}")
    return lat, lon


def _build_venue(
    row: Row,
    texts: dict[str, list[str]],
    derived: list[str],
    coords: dict[str, Any],
    coords_name: str,
    counties: dict[str, list[Any]],
    problems: list[str],
) -> Venue | None:
    """Check one row and build its record; the problems found are added to problems."""
    errors: list[str] = []
    rid, name, city, category = row["id"], row["name"], row["city"], row["category"]
    if not name:
        errors.append("name is empty")
    if category not in CATEGORY_LABELS:
        errors.append(f"category {category!r} is not one of: {', '.join(CATEGORY_LABELS)}")
    if row["brand"] and not row["branch"]:
        errors.append(f"branch is empty but brand is {row['brand']!r}; players type brand + branch")

    if name and not texts:
        errors.append("no answer left: every spelling is shared with another row")
    elif texts and not any(_is_typeable(text) for spellings in texts.values() for text in spellings):
        spellings = [text for group in texts.values() for text in group]
        errors.append(
            "no answer can be typed in Discord as it is written (parse_guesses must return the text unchanged); "
            f"spellings: {', '.join(map(repr, spellings))}"
        )

    polygons = counties.get(norm(city))
    if polygons is None:
        errors.append(f"city {city!r} is not a county or city on the map")
    lat, lon = _check_coord(coords.get(rid), city, polygons, coords_name, errors)

    district = find_district(row["address"], city)
    hints: list[str] = []
    if name and category in CATEGORY_LABELS:
        hints = make_hints(name, CATEGORY_LABELS[category], city, district, row["address"])
        hint3 = norm(hints[2])
        errors.extend(
            f"hint3 {hints[2]!r} contains the answer {answer!r}, which would give it away"
            for answer in texts
            if len(answer) >= MIN_LEAK_LENGTH and answer in hint3
        )

    if errors:
        problems.extend(f"{rid} {name}: {error}" for error in errors)
        return None
    return {
        "id": rid,
        "name": name,
        "brand": row["brand"],
        "branch": row["branch"],
        "category": category,
        "category_label": CATEGORY_LABELS[category],
        "city": city,
        "district": district,
        "address": row["address"],
        "lat": lat,
        "lon": lon,
        "answers": [*texts, *derived],
        "hints": hints,
    }


# --- the build ---------------------------------------------------------------------------


def build_with_report(
    *,
    livehouses_csv: Path = LIVEHOUSES_CSV,
    coords_json: Path = COORDS_JSON,
    counties_json: Path = COUNTIES_JSON,
) -> BuildResult:
    """Build every venue record and report the answers removed as ambiguous.

    Raises BuildError, carrying every problem found, when any check fails.
    """
    problems: list[str] = []
    all_rows = _read_rows(livehouses_csv, problems)
    coords = _read_coords(coords_json, problems)
    if coords is None:
        raise BuildError(problems)

    for row in all_rows:
        if row["keep"] not in ("Y", "N"):
            problems.append(f"{row['id']} {row['name']}: keep {row['keep']!r} is not Y or N")
    ids = {row["id"] for row in all_rows}
    problems.extend(f"{coords_json.name}: id {rid!r} is not in {livehouses_csv.name}" for rid in sorted(coords) if rid not in ids)

    rows = [row for row in all_rows if row["keep"] == "Y"]
    brand_rows = Counter(norm(row["brand"]) for row in rows if row["brand"])
    brands = _brand_examples(rows)
    answers = {row["id"]: _answer_texts(row, brand_rows) for row in rows}
    explicit = {row["id"]: list(answers[row["id"]]) for row in rows}
    _check_bare_brands(rows, answers, brands, problems)
    ambiguous = _remove_ambiguous(answers, {row["id"]: row["name"] for row in rows}, set(brands), problems)
    derived = _derive(rows, answers, explicit, brands)

    counties = load_counties(counties_json)
    venues = [
        venue
        for row in rows
        if (venue := _build_venue(row, answers[row["id"]], derived.keys[row["id"]], coords, coords_json.name, counties, problems))
        is not None
    ]
    if problems:
        raise BuildError(problems)
    return BuildResult(sorted(venues, key=lambda venue: venue["id"]), brands, ambiguous, derived.added, derived.dropped)


def build(
    *,
    livehouses_csv: Path = LIVEHOUSES_CSV,
    coords_json: Path = COORDS_JSON,
    counties_json: Path = COUNTIES_JSON,
) -> dict[str, Any]:
    """The content of livehouses.json: {"venues": [...], "brands": {...}}."""
    result = build_with_report(livehouses_csv=livehouses_csv, coords_json=coords_json, counties_json=counties_json)
    return {"venues": result.venues, "brands": result.brands}


# --- command line ------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build games/livehouses/livehouses.json.")
    parser.add_argument("--livehouses", type=Path, default=LIVEHOUSES_CSV, help="reviewed live house list (CSV)")
    parser.add_argument("--coords", type=Path, default=COORDS_JSON, help="coordinates (JSON)")
    parser.add_argument("--counties", type=Path, default=COUNTIES_JSON, help="county borders (TopoJSON)")
    parser.add_argument("--out", type=Path, default=OUT_JSON, help="file to write")
    args = parser.parse_args(argv)

    try:
        result = build_with_report(livehouses_csv=args.livehouses, coords_json=args.coords, counties_json=args.counties)
    except BuildError as error:
        print(f"build failed with {len(error.problems)} problem(s):", file=sys.stderr)
        for problem in error.problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    except OSError as error:
        # An input file that is missing or cannot be opened; the message names it. A ValueError is not caught
        # here: input files with a bad encoding or syntax become BuildError, so any other one is a bug.
        print(f"build failed: cannot read the inputs ({error})", file=sys.stderr)
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    content = {"venues": result.venues, "brands": result.brands}
    args.out.write_text(json.dumps(content, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")

    names = {venue["id"]: venue["name"] for venue in result.venues}
    print(f"derived {result.derived} short answer(s); dropped {len(result.derived_dropped)} derived answer(s) as ambiguous")
    if result.ambiguous:
        print(f"{len(result.ambiguous)} ambiguous answer(s) removed from every row that had them:")
        for answer, ids in result.ambiguous.items():
            print(f"  {answer!r}: " + ", ".join(f"{rid} {names[rid]}" for rid in ids))
    else:
        print("no ambiguous answers")
    print(f"wrote {len(result.venues)} venues and {len(result.brands)} brands to {_shown(args.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
