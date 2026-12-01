"""Build games/festivals/festivals.json from the reviewed festival list, the alias list and the coordinates.

Usage (from the project root):
    python3.11 tools/build_festivals.py

Inputs:
    data/review/festivals.csv             Reviewed festival list (UTF-8 with BOM, "|" between aliases)
    data/festival_aliases.csv             Reviewed extra aliases; only the columns id and extra_aliases are used
    data/festival_coords.json             {id: {lat, lon, precision, source}} for every festival
    games/universities/counties-10t.json  County borders, used to check that each point lies in its city
    data/festival_images.json             {id: {kind, edition_year, image_url, source_page, pos?}} for each festival
                                          that has a wristband image; the image is games/festivals/img/<id>.webp

Output: one record per festival, sorted by id:
    id, name, genre, genre_label, venue, city, first_year, last_year, status ("active"|"ended"),
    bonus (keep == "N"), lat, lon, answers (normalized, no duplicates), hints (three texts),
    image ("img/<id>.webp" or null), image_pos (CSS object-position or null)

Derived answers: besides the explicit answers, each festival gets short names derived from them (tools/aliases.py):
a name without its ending (濱海搖滾音樂祭 -> 濱海), the other two endings 音樂祭 / 音樂節 / 音樂季, a name without a
leading county or city, and the Chinese and the Latin part of a mixed name. A derived name that is an explicit answer
of another festival, or that two or more festivals derive, is dropped, so a derived name never takes an answer away.
They come after the explicit answers in "answers".

Checks (every problem is listed before the build stops, and nothing is written):
    - An answer that belongs to two or more festivals is removed from all of them and shown in the
      report. A festival left without any answer fails the build. When the shared answer is the name
      of one of the festivals, the build fails instead and names the alias and the festival whose name
      it repeats (removing it would take that festival's official name away).
    - Each festival needs one answer whose original spelling Discord can carry: parse_guesses(text)
      must return exactly [text]. Answers removed as ambiguous do not count.
    - The coordinates must exist and lie inside the festival's city.
    - festival_aliases.csv may not mention an id that festivals.csv does not have.
    - Each entry of festival_images.json needs a festival in festivals.csv, a kind of "kv" or "wristband" and
      its .webp file; a .webp file in the image folder without an entry is a mistake too (it is never shown).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
# Running "python tools/build_festivals.py" puts tools/ on the path, not the project root.
sys.path.insert(0, str(ROOT))

from scores import parse_guesses  # noqa: E402
from textnorm import norm  # noqa: E402
from tools.aliases import FESTIVAL_RULES, derive_aliases  # noqa: E402
from tools.build_universities import load_counties, point_in_rings  # noqa: E402

FESTIVALS_CSV = ROOT / "data/review/festivals.csv"
ALIASES_CSV = ROOT / "data/festival_aliases.csv"
COORDS_JSON = ROOT / "data/festival_coords.json"
COUNTIES_JSON = ROOT / "games/universities/counties-10t.json"
IMAGES_JSON = ROOT / "data/festival_images.json"
IMAGES_DIR = ROOT / "games/festivals/img"
OUT_JSON = ROOT / "games/festivals/festivals.json"
# Where the page finds an image, relative to games/festivals/ (the folder of festivals.json).
IMAGE_URL_DIR = "img"
IMAGE_KINDS = ("kv", "wristband")

# The columns of each CSV that the build reads (the others are reviewer notes).
FESTIVAL_FIELDS = ("id", "name", "aliases", "genre", "main_venue", "city", "first_year", "last_year", "status", "keep")
ALIAS_FIELDS = ("id", "extra_aliases")

GENRE_LABELS: dict[str, str] = {
    "rock": "搖滾",
    "indie": "獨立音樂",
    "electronic": "電子音樂",
    "jazz": "爵士",
    "indigenous": "原住民音樂",
    "pop": "流行",
    "hiphop": "嘻哈",
    "mixed": "綜合",
    "other": "其他",
}
STATUSES = ("active", "ended")
HIDDEN_CHARACTER = "○"

Festival = dict[str, Any]
_YEAR = re.compile(r"[0-9]{4}")


class BuildError(Exception):
    """The build found problems in its inputs; problems holds one message per problem."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("build failed:\n  " + "\n  ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class BuildResult:
    festivals: list[Festival]
    # Answer shared by several festivals -> their ids. The answer is removed from all of them.
    ambiguous: dict[str, list[str]]
    # How many derived answers were added to the records, and the derived answers dropped because of a collision
    # (answer -> ids of the festivals that derived it).
    derived: int = 0
    derived_dropped: dict[str, list[str]] = field(default_factory=dict)


# --- hints -------------------------------------------------------------------------------


def make_hints(name: str, genre_label: str, first_year: int, last_year: int, status: str, venue: str) -> list[str]:
    """The three hints, in the order the game gives them: years and genre, name length, venue."""
    state = "仍在辦" if status == "active" else "已停辦"
    if first_year == last_year:
        years = f"{first_year} 年，{state}，{genre_label}"
    elif status == "active":
        years = f"{first_year} 年起，{genre_label}"
    else:
        years = f"{first_year} 至 {last_year} 年，{state}，{genre_label}"
    first, rest = name[0], name[1:]
    masked = first + "".join(ch if ch.isspace() else HIDDEN_CHARACTER for ch in rest)
    return [years, masked, venue]


# --- reading the inputs ------------------------------------------------------------------


def _split_items(text: str) -> list[str]:
    """Split a "|" separated cell; empty items are dropped."""
    return [item.strip() for item in text.split("|") if item.strip()]


def _read_csv(path: Path, fields: Sequence[str]) -> list[dict[str, str]]:
    """Read the wanted columns of a reviewed CSV (BOM and CRLF accepted) with every cell stripped.

    Rows without any value in these columns, such as the empty rows a spreadsheet leaves, are skipped.
    """
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            missing = [field for field in fields if field not in (reader.fieldnames or [])]
            if missing:
                raise BuildError([f"{path.name}: missing column(s): {', '.join(missing)}"])
            rows = [{field: (row.get(field) or "").strip() for field in fields} for row in reader]
    except UnicodeDecodeError as error:
        raise BuildError(
            [f"{path.name}: is not valid UTF-8 ({error}); save the file as UTF-8 (in Excel: 「CSV UTF-8（逗號分隔）」)"]
        ) from error
    return [row for row in rows if any(row.values())]


def _read_festival_rows(path: Path, problems: list[str]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in _read_csv(path, FESTIVAL_FIELDS):
        if not row["id"]:
            problems.append(f"{path.name}: a row without an id (name {row['name']!r})")
        elif row["id"] in seen:
            problems.append(f"{row['id']}: appears more than once in {path.name}")
        else:
            seen.add(row["id"])
            rows.append(row)
    return rows


def _read_extra_aliases(path: Path, known_ids: set[str], festivals_name: str, problems: list[str]) -> dict[str, list[str]]:
    extras: dict[str, list[str]] = {}
    for row in _read_csv(path, ALIAS_FIELDS):
        fid = row["id"]
        if fid not in known_ids:
            problems.append(f"{path.name}: id {fid!r} is not in {festivals_name}")
        elif fid in extras:
            problems.append(f"{path.name}: id {fid!r} appears more than once")
        else:
            extras[fid] = _split_items(row["extra_aliases"])
    return extras


# --- answers -----------------------------------------------------------------------------


def _answer_texts(row: dict[str, str], extra_aliases: list[str]) -> dict[str, list[str]]:
    """Normalized answer -> the spellings it came from: the name, then the aliases, then the extra aliases."""
    texts: dict[str, list[str]] = {}
    for text in [row["name"], *_split_items(row["aliases"]), *extra_aliases]:
        key = norm(text)
        if key and text not in texts.setdefault(key, []):
            texts[key].append(text)
    return texts


def _name_collisions(
    answer: str, ids: list[str], names: dict[str, str], answers: dict[str, dict[str, list[str]]]
) -> list[str]:
    """Problems for a shared answer that is the name of at least one of the festivals sharing it."""
    owners = [fid for fid in ids if norm(names[fid]) == answer]
    first = owners[0]
    found = [
        f"{fid} {names[fid]}: alias {', '.join(map(repr, answers[fid][answer]))} is the same answer as the name of "
        f"{first} {names[first]}; remove that alias from {fid}"
        for fid in ids
        if fid not in owners
    ]
    found.extend(
        f"{fid} {names[fid]}: the name is the same answer as the name of {first} {names[first]}; two festivals "
        "cannot have the same name"
        for fid in owners[1:]
    )
    return found


def _remove_ambiguous(
    answers: dict[str, dict[str, list[str]]], names: dict[str, str], problems: list[str]
) -> dict[str, list[str]]:
    """Drop every answer that belongs to two or more festivals; return answer -> ids that had it.

    An answer that is one festival's own name is not dropped: dropping it would take that festival's official
    name away, so it is added to problems and left in place (the build fails anyway).
    """
    owners: dict[str, list[str]] = {}
    for fid, texts in answers.items():
        for answer in texts:
            owners.setdefault(answer, []).append(fid)
    ambiguous: dict[str, list[str]] = {}
    for answer, holders in sorted(owners.items()):
        if len(holders) < 2:
            continue
        ids = sorted(holders)
        if any(norm(names[fid]) == answer for fid in ids):
            problems.extend(_name_collisions(answer, ids, names, answers))
        else:
            ambiguous[answer] = ids
            for fid in ids:
                del answers[fid][answer]
    return ambiguous


def _is_typeable(text: str) -> bool:
    """True when the bot reads the text, typed as is in Discord, as exactly this one guess."""
    return parse_guesses(text) == [text]


# --- one festival ------------------------------------------------------------------------


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _read_year(row: dict[str, str], field: str, errors: list[str]) -> int:
    value = row[field]
    if not _YEAR.fullmatch(value):
        errors.append(f"{field} {value!r} is not a four-digit year")
        return 0
    return int(value)


def _build_festival(
    row: dict[str, str],
    texts: dict[str, list[str]],
    derived: list[str],
    coords: dict[str, Any],
    counties: dict[str, list[Any]],
    images: dict[str, Any],
    images_dir: Path,
    problems: list[str],
) -> Festival | None:
    """Check one festival and build its record; the problems found are added to problems."""
    errors: list[str] = []
    fid, name, genre, status = row["id"], row["name"], row["genre"], row["status"]
    if not name:
        errors.append("name is empty")
    if not row["main_venue"]:
        errors.append("main_venue is empty, it is the third hint")
    if genre not in GENRE_LABELS:
        errors.append(f"genre {genre!r} is not one of: {', '.join(GENRE_LABELS)}")
    if status not in STATUSES:
        errors.append(f"status {status!r} is not one of: {', '.join(STATUSES)}")
    if row["keep"] not in ("Y", "N"):
        errors.append(f"keep {row['keep']!r} is not Y or N")
    first_year, last_year = _read_year(row, "first_year", errors), _read_year(row, "last_year", errors)
    if first_year and last_year and last_year < first_year:
        errors.append(f"last_year {last_year} is earlier than first_year {first_year}")

    if name and not texts:
        errors.append("no answer left: every spelling is shared with another festival")
    elif texts and not any(_is_typeable(text) for spellings in texts.values() for text in spellings):
        spellings = [text for group in texts.values() for text in group]
        errors.append(
            "no answer can be typed in Discord as it is written (parse_guesses must return the text unchanged); "
            f"spellings: {', '.join(map(repr, spellings))}"
        )

    polygons = counties.get(norm(row["city"]))
    if polygons is None:
        errors.append(f"city {row['city']!r} is not a county or city on the map")
    coord = coords.get(fid)
    lat = lon = 0.0
    if not (isinstance(coord, dict) and _is_number(coord.get("lat")) and _is_number(coord.get("lon"))):
        errors.append("no usable coordinates in the coordinates file (lat and lon must be numbers)")
    else:
        lat, lon = coord["lat"], coord["lon"]
        if polygons is not None and not any(point_in_rings(lon, lat, polygon) for polygon in polygons):
            errors.append(f"coordinates ({lat}, {lon}) are not inside {row['city']}")
    image, image_pos = _check_image(fid, images, images_dir, errors)

    if errors:
        problems.extend(f"{fid} {name}: {error}" for error in errors)
        return None
    return {
        "id": fid,
        "name": name,
        "genre": genre,
        "genre_label": GENRE_LABELS[genre],
        "venue": row["main_venue"],
        "city": row["city"],
        "first_year": first_year,
        "last_year": last_year,
        "status": status,
        "bonus": row["keep"] == "N",
        "lat": lat,
        "lon": lon,
        "answers": [*texts, *derived],
        "hints": make_hints(name, GENRE_LABELS[genre], first_year, last_year, status, row["main_venue"]),
        "image": image,
        "image_pos": image_pos,
    }


def _check_image(fid: str, images: dict[str, Any], images_dir: Path, errors: list[str]) -> tuple[str | None, str | None]:
    """The page path and crop position of the festival's image, or (None, None) when it has no entry."""
    if fid not in images:
        return None, None
    entry = images[fid]
    if not isinstance(entry, dict):
        errors.append("festival_images.json: the entry must be a JSON object")
        return None, None
    if entry.get("kind") not in IMAGE_KINDS:
        errors.append(f"festival_images.json: kind {entry.get('kind')!r} is not one of: {', '.join(IMAGE_KINDS)}")
    if not (images_dir / f"{fid}.webp").is_file():
        errors.append(f"festival_images.json has an entry but the image file {images_dir.name}/{fid}.webp is missing")
    pos = entry.get("pos")
    if pos is not None and not (isinstance(pos, str) and pos.strip()):
        errors.append(f"festival_images.json: pos {pos!r} must be a CSS object-position text such as 'center 30%'")
        pos = None
    return f"{IMAGE_URL_DIR}/{fid}.webp", pos


def _read_images(path: Path, images_dir: Path, known_ids: set[str], problems: list[str]) -> dict[str, Any]:
    """The image entries, keyed by festival id; problems found in the file and the folder are added to problems."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        problems.append(f"{path.name}: file not found ({path})")
        return {}
    except UnicodeDecodeError as error:
        problems.append(f"{path.name}: is not valid UTF-8 ({error}); save the file as UTF-8")
        return {}
    except json.JSONDecodeError as error:
        problems.append(f"{path.name}: is not valid JSON ({error})")
        return {}
    if not isinstance(data, dict):
        problems.append(f"{path.name}: the top level must be a JSON object keyed by festival id")
        return {}
    problems.extend(
        f"{path.name}: id {fid!r} is not in festivals.csv" for fid in sorted(data) if fid not in known_ids
    )
    on_disk = {file.stem for file in images_dir.glob("*.webp")} if images_dir.is_dir() else set()
    problems.extend(
        f"{images_dir.name}/{stem}.webp has no entry in {path.name}, so it would never be shown"
        for stem in sorted(on_disk - data.keys())
    )
    return data


# --- the build ---------------------------------------------------------------------------


def _read_coords(path: Path, problems: list[str]) -> dict[str, Any] | None:
    """The coordinates file as a dict; when it cannot be used, add a problem naming the file and return None."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as error:
        problems.append(f"{path.name}: is not valid UTF-8 ({error}); save the file as UTF-8")
        return None
    except json.JSONDecodeError as error:
        problems.append(f"{path.name}: is not valid JSON ({error})")
        return None
    if not isinstance(data, dict):
        problems.append(f"{path.name}: the top level must be a JSON object keyed by festival id")
        return None
    return data


def build_with_report(
    *,
    festivals_csv: Path = FESTIVALS_CSV,
    aliases_csv: Path = ALIASES_CSV,
    coords_json: Path = COORDS_JSON,
    counties_json: Path = COUNTIES_JSON,
    images_json: Path = IMAGES_JSON,
    images_dir: Path = IMAGES_DIR,
) -> BuildResult:
    """Build every festival record and report the answers removed as ambiguous.

    Raises BuildError, carrying every problem found, when any check fails.
    """
    problems: list[str] = []
    rows = _read_festival_rows(festivals_csv, problems)
    extras = _read_extra_aliases(aliases_csv, {row["id"] for row in rows}, festivals_csv.name, problems)
    answers = {row["id"]: _answer_texts(row, extras.get(row["id"], [])) for row in rows}
    explicit = {fid: list(texts) for fid, texts in answers.items()}
    ambiguous = _remove_ambiguous(answers, {row["id"]: row["name"] for row in rows}, problems)
    sources = {fid: [text for spellings in texts.values() for text in spellings] for fid, texts in answers.items()}
    derived = derive_aliases(sources, explicit, FESTIVAL_RULES)

    images = _read_images(images_json, images_dir, {row["id"] for row in rows}, problems)
    coords = _read_coords(coords_json, problems)
    if coords is None:
        raise BuildError(problems)
    counties = load_counties(counties_json)
    festivals = [
        festival
        for row in rows
        if (festival := _build_festival(
            row, answers[row["id"]], derived.keys[row["id"]], coords, counties, images, images_dir, problems
        ))
        is not None
    ]
    if problems:
        raise BuildError(problems)
    return BuildResult(
        sorted(festivals, key=lambda festival: festival["id"]), ambiguous, derived.added, derived.dropped
    )


def build(
    *,
    festivals_csv: Path = FESTIVALS_CSV,
    aliases_csv: Path = ALIASES_CSV,
    coords_json: Path = COORDS_JSON,
    counties_json: Path = COUNTIES_JSON,
    images_json: Path = IMAGES_JSON,
    images_dir: Path = IMAGES_DIR,
) -> list[Festival]:
    """The festival records, sorted by id (see build_with_report for the ambiguity report)."""
    return build_with_report(
        festivals_csv=festivals_csv,
        aliases_csv=aliases_csv,
        coords_json=coords_json,
        counties_json=counties_json,
        images_json=images_json,
        images_dir=images_dir,
    ).festivals


# --- command line ------------------------------------------------------------------------


def _shown(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build games/festivals/festivals.json.")
    parser.add_argument("--festivals", type=Path, default=FESTIVALS_CSV, help="reviewed festival list (CSV)")
    parser.add_argument("--aliases", type=Path, default=ALIASES_CSV, help="reviewed extra aliases (CSV)")
    parser.add_argument("--coords", type=Path, default=COORDS_JSON, help="coordinates (JSON)")
    parser.add_argument("--counties", type=Path, default=COUNTIES_JSON, help="county borders (TopoJSON)")
    parser.add_argument("--images", type=Path, default=IMAGES_JSON, help="wristband image records (JSON)")
    parser.add_argument("--images-dir", type=Path, default=IMAGES_DIR, help="folder of the <id>.webp wristband images")
    parser.add_argument("--out", type=Path, default=OUT_JSON, help="file to write")
    args = parser.parse_args(argv)

    try:
        result = build_with_report(
            festivals_csv=args.festivals,
            aliases_csv=args.aliases,
            coords_json=args.coords,
            counties_json=args.counties,
            images_json=args.images,
            images_dir=args.images_dir,
        )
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
    args.out.write_text(json.dumps(result.festivals, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")

    names = {festival["id"]: festival["name"] for festival in result.festivals}
    if result.ambiguous:
        print(f"{len(result.ambiguous)} ambiguous answer(s) removed from every festival that had them:")
        for answer, ids in result.ambiguous.items():
            print(f"  {answer!r}: " + ", ".join(f"{fid} {names[fid]}" for fid in ids))
    else:
        print("no ambiguous answers")
    print(f"derived {result.derived} short answer(s); dropped {len(result.derived_dropped)} derived answer(s) as ambiguous")
    bonus = sum(festival["bonus"] for festival in result.festivals)
    print(
        f"wrote {len(result.festivals)} festivals ({len(result.festivals) - bonus} regular, {bonus} bonus) "
        f"to {_shown(args.out)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
