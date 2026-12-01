import csv
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from textnorm import norm
from tools.build_festivals import (
    FESTIVALS_CSV,
    GENRE_LABELS,
    OUT_JSON,
    BuildError,
    build,
    build_with_report,
    main,
    make_hints,
)
from tools.validate_review_lists import FESTIVAL_COLUMNS

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools/build_festivals.py"
COUNTIES_JSON = ROOT / "games/universities/counties-10t.json"

ALIAS_COLUMNS = ("id", "name", "keep", "extra_aliases", "typeable_existing", "notes")

Festival = dict[str, Any]

# (lat, lon) points that lie well inside the named county or city.
TAIPEI = (25.0339, 121.5645)
TAICHUNG = (24.1477, 120.6736)
TAITUNG = (22.7583, 121.1444)

ROW_BASE = {
    "id": "FE-001",
    "name": "測試祭",
    "aliases": "",
    "genre": "rock",
    "main_venue": "測試公園",
    "city": "臺北市",
    "first_year": "2010",
    "last_year": "2019",
    "status": "ended",
    "sources": "https://example.com/a",
    "uncertain": "N",
    "keep": "Y",
    "notes": "",
}


def festival_row(fid: str = "FE-001", **overrides: str) -> dict[str, str]:
    return {**ROW_BASE, "id": fid, **overrides}


def write_csv(path: Path, columns: tuple[str, ...], rows: list[dict[str, str]]) -> Path:
    # Same shape as the reviewed files: a BOM and CRLF line ends (what Excel writes).
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)
    return path


def make_inputs(
    tmp_path: Path,
    rows: list[dict[str, str]],
    *,
    extras: dict[str, str] | None = None,
    points: dict[str, tuple[float, float]] | None = None,
) -> dict[str, Path]:
    """Write small input files; every festival gets a point in Taipei unless points says otherwise."""
    alias_rows = [
        {"id": fid, "name": "", "keep": "Y", "extra_aliases": value, "typeable_existing": "", "notes": ""}
        for fid, value in (extras or {}).items()
    ]
    coords = {
        row["id"]: {"lat": lat, "lon": lon, "precision": "venue", "source": "test"}
        for row in rows
        for lat, lon in [(points or {}).get(row["id"], TAIPEI)]
    }
    coords_json = tmp_path / "festival_coords.json"
    coords_json.write_text(json.dumps(coords), encoding="utf-8")
    images_json = tmp_path / "festival_images.json"
    images_json.write_text("{}", encoding="utf-8")
    images_dir = tmp_path / "img"
    images_dir.mkdir(exist_ok=True)
    return {
        "festivals_csv": write_csv(tmp_path / "festivals.csv", FESTIVAL_COLUMNS, rows),
        "aliases_csv": write_csv(tmp_path / "festival_aliases.csv", ALIAS_COLUMNS, alias_rows),
        "coords_json": coords_json,
        "counties_json": COUNTIES_JSON,
        "images_json": images_json,
        "images_dir": images_dir,
    }


def run_build(
    tmp_path: Path,
    rows: list[dict[str, str]],
    *,
    extras: dict[str, str] | None = None,
    points: dict[str, tuple[float, float]] | None = None,
) -> list[Festival]:
    return build(**make_inputs(tmp_path, rows, extras=extras, points=points))


def failure(
    tmp_path: Path,
    rows: list[dict[str, str]],
    *,
    extras: dict[str, str] | None = None,
    points: dict[str, tuple[float, float]] | None = None,
) -> list[str]:
    """Run a build that must fail and return its problems."""
    with pytest.raises(BuildError) as excinfo:
        build(**make_inputs(tmp_path, rows, extras=extras, points=points))
    return excinfo.value.problems


def by_id(festivals: list[Festival]) -> dict[str, Festival]:
    return {str(f["id"]): f for f in festivals}


# --- hints -------------------------------------------------------------------------------


def test_hint_texts(tmp_path: Path) -> None:
    rows = [
        # Still running: only the first year is shown.
        festival_row("FE-001", name="浮現祭", genre="indie", first_year="2019", last_year="2025",
                     status="active", main_venue="新北市政府"),
        # Ended: both years, then "已停辦".
        festival_row("FE-002", name="ULTRA Taiwan 超世代音樂節", aliases="Ultra Taiwan", genre="electronic",
                     first_year="2010", last_year="2019", status="ended", main_venue="大佳河濱公園"),
        # First and last edition in the same year.
        festival_row("FE-003", name="樂托邦", genre="jazz", first_year="2017", last_year="2017",
                     status="ended", main_venue="埔心農場"),
    ]  # fmt: skip
    festivals = by_id(run_build(tmp_path, rows))
    assert festivals["FE-001"]["hints"] == ["2019 年起，獨立音樂", "浮○○", "新北市政府"]
    assert festivals["FE-002"]["hints"] == [
        "2010 至 2019 年，已停辦，電子音樂",
        "U○○○○ ○○○○○○ ○○○○○○",
        "大佳河濱公園",
    ]
    assert festivals["FE-003"]["hints"] == ["2017 年，已停辦，爵士", "樂○○", "埔心農場"]


@pytest.mark.parametrize(
    ("status", "expected"),
    [("active", "2026 年，仍在辦，流行"), ("ended", "2026 年，已停辦，流行")],
)
def test_same_year_hint_follows_the_status(status: str, expected: str) -> None:
    assert make_hints("某祭", "流行", 2026, 2026, status, "某地")[0] == expected


def test_active_hint_ignores_the_last_year() -> None:
    assert make_hints("某某祭", "流行", 2012, 2025, "active", "某地")[0] == "2012 年起，流行"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("浮現祭", "浮○○"),
        ("A", "A"),
        ("Looptopia", "L○○○○○○○○"),
        ("樂托邦 Looptopia", "樂○○ ○○○○○○○○○"),
        ("Park Park Carnival", "P○○○ ○○○○ ○○○○○○○○"),
    ],
)
def test_second_hint_keeps_the_first_character_and_the_spaces(name: str, expected: str) -> None:
    assert make_hints(name, "搖滾", 2010, 2019, "ended", "某地")[1] == expected


def test_genre_labels_are_the_agreed_chinese_names(tmp_path: Path) -> None:
    assert GENRE_LABELS == {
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
    rows = [festival_row(f"FE-{n:03d}", name=f"第{n}祭", genre=genre) for n, genre in enumerate(GENRE_LABELS, start=1)]
    for festival in run_build(tmp_path, rows):
        assert festival["genre_label"] == GENRE_LABELS[str(festival["genre"])]
        assert str(festival["hints"][0]).endswith(f"，{festival['genre_label']}")


# --- answers -----------------------------------------------------------------------------


def test_answers_are_normalized_deduplicated_and_ordered(tmp_path: Path) -> None:
    row = festival_row(name="Foo Fest", aliases="foo fest|台北祭|FOO FEST||Bar")
    (festival,) = run_build(tmp_path, [row], extras={"FE-001": "Baz|臺北祭|bar"})
    # name first, then the list's aliases, then the extra aliases; 台 and 臺 are one spelling.
    # The derived short name "foo" (Fest dropped) comes after the explicit ones.
    assert festival["answers"] == ["foofest", "臺北祭", "bar", "baz", "foo"]


def test_extra_aliases_for_a_row_without_aliases(tmp_path: Path) -> None:
    row = festival_row(name="ULTRA Taiwan 超世代音樂節", aliases="")
    (festival,) = run_build(tmp_path, [row], extras={"FE-001": "Ultra|超世代"})
    assert festival["answers"][:3] == ["ultrataiwan超世代音樂節", "ultra", "超世代"]


def test_ambiguous_answer_is_removed_from_both(tmp_path: Path) -> None:
    rows = [
        festival_row("FE-001", name="甲音樂祭", aliases="共用|Alpha"),
        festival_row("FE-002", name="乙音樂祭", aliases="Beta"),
    ]
    inputs = make_inputs(tmp_path, rows, extras={"FE-002": "共 用"})
    result = build_with_report(**inputs)
    assert result.ambiguous == {"共用": ["FE-001", "FE-002"]}
    festivals = by_id(result.festivals)
    assert festivals["FE-001"]["answers"][:2] == ["甲音樂祭", "alpha"]
    assert festivals["FE-002"]["answers"][:2] == ["乙音樂祭", "beta"]
    assert "共用" not in festivals["FE-001"]["answers"] + festivals["FE-002"]["answers"]


def test_alias_equal_to_another_festivals_name_fails_and_names_both(tmp_path: Path) -> None:
    rows = [festival_row("FE-001", name="甲音樂祭"), festival_row("FE-002", name="乙音樂祭")]
    # Without the check, FE-001 would lose its own official name as an ambiguous answer.
    problems = failure(tmp_path, rows, extras={"FE-002": "甲 音樂祭"})
    assert len(problems) == 1
    assert problems[0].startswith("FE-002") and "FE-001" in problems[0] and "甲 音樂祭" in problems[0]


def test_alias_from_the_festival_list_equal_to_another_festivals_name_fails(tmp_path: Path) -> None:
    rows = [
        festival_row("FE-001", name="Alpha Fest"),
        festival_row("FE-002", name="乙音樂祭", aliases="ALPHA fest|Beta"),
    ]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1
    assert problems[0].startswith("FE-002") and "FE-001" in problems[0]


def test_each_alias_equal_to_another_festivals_name_is_reported(tmp_path: Path) -> None:
    rows = [
        festival_row("FE-001", name="甲音樂祭"),
        festival_row("FE-002", name="乙音樂祭", aliases="甲音樂祭"),
        festival_row("FE-003", name="丙音樂祭", aliases="甲音樂祭"),
    ]
    problems = failure(tmp_path, rows)
    assert len(problems) == 2
    assert problems[0].startswith("FE-002") and problems[1].startswith("FE-003")
    assert all("FE-001" in problem for problem in problems)


def test_two_festivals_with_the_same_name_fail_and_name_both(tmp_path: Path) -> None:
    rows = [festival_row("FE-001", name="Alpha Fest"), festival_row("FE-002", name="ALPHA fest")]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1
    assert problems[0].startswith("FE-002") and "FE-001" in problems[0] and "same name" in problems[0]


def test_answers_that_differ_only_by_case_or_accents_are_ambiguous(tmp_path: Path) -> None:
    rows = [
        festival_row("FE-001", name="甲音樂祭", aliases="Café Fest"),
        festival_row("FE-002", name="乙音樂祭", aliases="CAFE  fest"),
        festival_row("FE-003", name="丙音樂祭", aliases="Cafe Fest|台南祭"),
        festival_row("FE-004", name="丁音樂祭", aliases="臺南祭"),
    ]
    result = build_with_report(**make_inputs(tmp_path, rows))
    assert result.ambiguous == {"cafefest": ["FE-001", "FE-002", "FE-003"], "臺南祭": ["FE-003", "FE-004"]}
    assert all("cafefest" not in f["answers"] for f in result.festivals)


def test_no_ambiguity_gives_an_empty_report(tmp_path: Path) -> None:
    rows = [festival_row("FE-001", name="甲音樂祭"), festival_row("FE-002", name="乙音樂祭")]
    assert build_with_report(**make_inputs(tmp_path, rows)).ambiguous == {}


def test_row_left_without_answers_fails(tmp_path: Path) -> None:
    # A name is always its own answer unless it normalizes to nothing (here a lone combining accent), so the
    # shared alias, removed from both rows, leaves FE-001 with no answer at all.
    rows = [
        festival_row("FE-001", name="́", aliases="共用"),
        festival_row("FE-002", name="乙音樂祭", aliases="共用"),
    ]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1
    assert "FE-001" in problems[0] and "no answer left" in problems[0]


def test_row_without_typeable_answer_fails(tmp_path: Path) -> None:
    # A Latin phrase followed by a Chinese word is two guesses, so the name cannot be typed as one answer.
    rows = [festival_row("FE-001", name="Alpha 測試祭"), festival_row("FE-002", name="乙音樂祭")]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1
    assert "FE-001" in problems[0] and "typed" in problems[0] and "FE-002" not in problems[0]


def test_one_typeable_alias_is_enough(tmp_path: Path) -> None:
    row = festival_row(name="Alpha 測試祭", aliases="Alpha")
    (festival,) = run_build(tmp_path, [row])
    assert festival["answers"][:2] == ["alpha測試祭", "alpha"]


def test_an_ambiguous_answer_does_not_count_as_typeable(tmp_path: Path) -> None:
    rows = [
        festival_row("FE-001", name="Alpha 測試祭", aliases="Shared"),
        festival_row("FE-002", name="乙音樂祭", aliases="Shared"),
    ]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1
    assert "FE-001" in problems[0] and "typed" in problems[0]


def test_typeable_means_unchanged_by_parse_guesses(tmp_path: Path) -> None:
    # Two spaces: parse_guesses returns "Foo Fest", which differs from the text as written.
    problems = failure(tmp_path, [festival_row(name="Foo  Fest")])
    assert len(problems) == 1 and "typed" in problems[0]
    # The answer is still "foofest" once the single-space spelling is added as an alias.
    (festival,) = run_build(tmp_path, [festival_row(name="Foo  Fest", aliases="Foo Fest")])
    assert festival["answers"] == ["foofest", "foo"]


# --- derived answers --------------------------------------------------------------------


def test_short_names_are_derived_after_the_explicit_answers(tmp_path: Path) -> None:
    rows = [
        festival_row("FE-001", name="濱海搖滾音樂祭", aliases="Our Sea Chill Fest"),
        festival_row("FE-002", name="新月沙灣海洋音樂祭"),
    ]
    festivals = by_id(run_build(tmp_path, rows))
    first, second = festivals["FE-001"]["answers"], festivals["FE-002"]["answers"]
    assert first[:2] == ["濱海搖滾音樂祭", "ourseachillfest"]
    assert {"濱海", "濱海搖滾音樂節", "濱海搖滾音樂季", "ourseachill"} <= set(first[2:])
    assert second[0] == "新月沙灣海洋音樂祭" and "新月沙灣" in second[1:]
    assert len(first) == len(set(first))


def test_derived_name_equal_to_another_festivals_explicit_answer_is_dropped(tmp_path: Path) -> None:
    rows = [festival_row("FE-001", name="濱海搖滾音樂祭"), festival_row("FE-002", name="乙音樂祭", aliases="濱海")]
    result = build_with_report(**make_inputs(tmp_path, rows))
    festivals = by_id(result.festivals)
    assert "濱海" not in festivals["FE-001"]["answers"]
    assert "濱海" in festivals["FE-002"]["answers"]  # the explicit answer is kept
    assert "濱海" in result.derived_dropped and result.derived_dropped["濱海"] == ["FE-001"]
    assert result.ambiguous == {}


def test_derived_name_made_by_two_festivals_is_dropped_from_both(tmp_path: Path) -> None:
    rows = [festival_row("FE-001", name="河海音樂祭"), festival_row("FE-002", name="河海搖滾音樂節")]
    result = build_with_report(**make_inputs(tmp_path, rows))
    festivals = by_id(result.festivals)
    assert "河海" not in festivals["FE-001"]["answers"] + festivals["FE-002"]["answers"]
    assert result.derived_dropped["河海"] == ["FE-001", "FE-002"]


def test_no_explicit_answer_is_ever_removed_by_derivation(tmp_path: Path) -> None:
    rows = [
        festival_row("FE-001", name="濱海搖滾音樂祭", aliases="濱海音樂祭"),
        festival_row("FE-002", name="濱海音樂節", aliases="濱海"),
    ]
    explicit = {"FE-001": ["濱海搖滾音樂祭", "濱海音樂祭"], "FE-002": ["濱海音樂節", "濱海"]}
    festivals = by_id(run_build(tmp_path, rows))
    for fid, answers in explicit.items():
        assert festivals[fid]["answers"][: len(answers)] == answers


def test_derived_counts_are_reported(tmp_path: Path) -> None:
    rows = [festival_row("FE-001", name="濱海搖滾音樂祭"), festival_row("FE-002", name="濱海海洋音樂祭")]
    result = build_with_report(**make_inputs(tmp_path, rows))
    assert result.derived == sum(len(f["answers"]) - 1 for f in result.festivals)
    assert "濱海" in result.derived_dropped


# --- coordinates -------------------------------------------------------------------------


def test_coordinate_outside_city_fails(tmp_path: Path) -> None:
    problems = failure(tmp_path, [festival_row()], points={"FE-001": TAITUNG})
    assert len(problems) == 1
    assert "FE-001" in problems[0] and "not inside 臺北市" in problems[0]


def test_coordinate_inside_another_city_is_checked_against_that_city(tmp_path: Path) -> None:
    rows = [festival_row("FE-001", city="臺中市"), festival_row("FE-002", name="乙音樂祭", city="臺中市")]
    problems = failure(tmp_path, rows, points={"FE-001": TAICHUNG, "FE-002": TAIPEI})
    assert len(problems) == 1
    assert "FE-002" in problems[0] and "not inside 臺中市" in problems[0]


def test_missing_coordinate_fails(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    inputs["coords_json"].write_text("{}", encoding="utf-8")
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    assert len(excinfo.value.problems) == 1
    assert "FE-001" in excinfo.value.problems[0] and "coordinates" in excinfo.value.problems[0]


@pytest.mark.parametrize("coord", [{"lat": 25.0}, {"lat": "25.0", "lon": "121.5"}, {"lat": None, "lon": 121.5}, [25, 121]])
def test_unusable_coordinate_fails(tmp_path: Path, coord: object) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    inputs["coords_json"].write_text(json.dumps({"FE-001": coord}), encoding="utf-8")
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    assert "coordinates" in excinfo.value.problems[0]


def test_coordinates_are_copied_unchanged(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    inputs["coords_json"].write_text(
        json.dumps({"FE-001": {"lat": 25.0713763, "lon": 121.5218319, "precision": "area", "source": "x"}}),
        encoding="utf-8",
    )
    (festival,) = build(**inputs)
    assert (festival["lat"], festival["lon"]) == (25.0713763, 121.5218319)


# --- inputs ------------------------------------------------------------------------------


def test_unknown_alias_id_fails(tmp_path: Path) -> None:
    problems = failure(tmp_path, [festival_row()], extras={"FE-999": "Nope"})
    assert len(problems) == 1
    assert "FE-999" in problems[0] and "festival_aliases.csv" in problems[0]


def test_alias_id_listed_twice_fails(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [festival_row()], extras={"FE-001": "One"})
    with inputs["aliases_csv"].open("a", encoding="utf-8", newline="") as handle:
        handle.write("FE-001,,Y,Two,,\r\n")
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    assert len(excinfo.value.problems) == 1 and "FE-001" in excinfo.value.problems[0]


def test_festival_without_an_alias_row_is_fine(tmp_path: Path) -> None:
    rows = [festival_row("FE-001"), festival_row("FE-002", name="乙音樂祭")]
    festivals = by_id(run_build(tmp_path, rows, extras={"FE-002": "Beta"}))
    assert festivals["FE-001"]["answers"][:1] == ["測試祭"]
    assert festivals["FE-002"]["answers"][:2] == ["乙音樂祭", "beta"]


def test_duplicate_festival_id_fails(tmp_path: Path) -> None:
    rows = [festival_row("FE-001"), festival_row("FE-001", name="乙音樂祭")]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1 and "FE-001" in problems[0] and "more than once" in problems[0]


@pytest.mark.parametrize(
    ("override", "word"),
    [
        ({"genre": "metal"}, "genre"),
        ({"genre": ""}, "genre"),
        ({"status": "paused"}, "status"),
        ({"keep": "maybe"}, "keep"),
        ({"first_year": "abc"}, "first_year"),
        ({"last_year": ""}, "last_year"),
        ({"first_year": "2020", "last_year": "2019"}, "earlier"),
        ({"city": "火星市"}, "city"),
        ({"name": ""}, "name"),
        ({"main_venue": ""}, "main_venue"),
    ],
)
def test_invalid_field_fails_and_names_the_row(tmp_path: Path, override: dict[str, str], word: str) -> None:
    problems = failure(tmp_path, [festival_row(**override)])
    assert any("FE-001" in p and word in p for p in problems)


def test_missing_column_fails(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    columns = tuple(c for c in FESTIVAL_COLUMNS if c != "main_venue")
    rows = [{k: v for k, v in festival_row().items() if k != "main_venue"}]
    write_csv(inputs["festivals_csv"], columns, rows)
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    assert "main_venue" in excinfo.value.problems[0]


def test_blank_rows_from_a_spreadsheet_are_skipped(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    with inputs["festivals_csv"].open("a", encoding="utf-8", newline="") as handle:
        handle.write("," * (len(FESTIVAL_COLUMNS) - 1) + "\r\n")
    assert len(build(**inputs)) == 1


def test_output_is_sorted_by_id_and_has_the_agreed_fields(tmp_path: Path) -> None:
    rows = [festival_row("FE-B-002", name="乙音樂祭"), festival_row("FE-A-009", name="甲音樂祭")]
    festivals = run_build(tmp_path, rows)
    assert [f["id"] for f in festivals] == ["FE-A-009", "FE-B-002"]
    assert list(festivals[0]) == [
        "id", "name", "genre", "genre_label", "venue", "city", "first_year", "last_year",
        "status", "bonus", "lat", "lon", "answers", "hints", "image", "image_pos",
    ]  # fmt: skip
    assert festivals[0] | {"answers": None, "hints": None} == {
        "id": "FE-A-009", "name": "甲音樂祭", "genre": "rock", "genre_label": "搖滾", "venue": "測試公園",
        "city": "臺北市", "first_year": 2010, "last_year": 2019, "status": "ended", "bonus": False,
        "lat": TAIPEI[0], "lon": TAIPEI[1], "answers": None, "hints": None, "image": None, "image_pos": None,
    }  # fmt: skip


@pytest.mark.parametrize(("keep", "bonus"), [("Y", False), ("N", True)])
def test_bonus_flag_follows_keep(tmp_path: Path, keep: str, bonus: bool) -> None:
    (festival,) = run_build(tmp_path, [festival_row(keep=keep)])
    assert festival["bonus"] is bonus


def test_every_problem_is_listed_before_the_build_stops(tmp_path: Path) -> None:
    rows = [
        festival_row("FE-001", name="Alpha 測試祭"),  # nothing typeable
        festival_row("FE-002", name="乙音樂祭"),  # point outside the city
        festival_row("FE-003", name="丙音樂祭", genre="metal"),  # unknown genre
    ]
    problems = failure(tmp_path, rows, extras={"FE-999": "x"}, points={"FE-002": TAITUNG})
    assert len(problems) == 4
    for fid in ("FE-001", "FE-002", "FE-003", "FE-999"):
        assert sum(fid in p for p in problems) == 1


def test_a_missing_input_file_raises(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    inputs["coords_json"].unlink()
    with pytest.raises(FileNotFoundError):
        build(**inputs)


def save_as_cp950(path: Path) -> None:
    """Re-encode a UTF-8 file the way Excel's plain "CSV" (Big5 / cp950) export would."""
    path.write_bytes(path.read_text(encoding="utf-8-sig").encode("cp950"))


@pytest.mark.parametrize(("key", "file_name"), [("festivals_csv", "festivals.csv"), ("aliases_csv", "festival_aliases.csv")])
def test_csv_not_saved_as_utf8_fails_and_names_the_file(tmp_path: Path, key: str, file_name: str) -> None:
    inputs = make_inputs(tmp_path, [festival_row()], extras={"FE-001": "別名"})
    save_as_cp950(inputs[key])
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    (problem,) = excinfo.value.problems
    assert problem.startswith(file_name) and "UTF-8" in problem and "CSV UTF-8" in problem


def test_coords_with_a_json_syntax_error_fail_and_name_the_file(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    coords = inputs["coords_json"].read_text(encoding="utf-8")
    inputs["coords_json"].write_text(coords[:-1] + ",}", encoding="utf-8")  # trailing comma
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    (problem,) = excinfo.value.problems
    assert problem.startswith("festival_coords.json") and "JSON" in problem


def test_coords_not_saved_as_utf8_fail_and_name_the_file(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    inputs["coords_json"].write_bytes(json.dumps({"FE-001": {"source": "臺北"}}, ensure_ascii=False).encode("cp950"))
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    (problem,) = excinfo.value.problems
    assert problem.startswith("festival_coords.json") and "UTF-8" in problem


@pytest.mark.parametrize("text", ["[]", "[[25.0, 121.5]]", '"FE-001"', "null", "12"])
def test_coords_that_are_not_an_object_fail_and_name_the_file(tmp_path: Path, text: str) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    inputs["coords_json"].write_text(text, encoding="utf-8")
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    (problem,) = excinfo.value.problems
    assert problem.startswith("festival_coords.json") and "object" in problem


def test_problems_found_before_an_unreadable_coords_file_are_kept(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [festival_row("FE-001"), festival_row("FE-001", name="乙音樂祭")])
    inputs["coords_json"].write_text("{", encoding="utf-8")
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    assert any("more than once" in p for p in excinfo.value.problems)
    assert any(p.startswith("festival_coords.json") for p in excinfo.value.problems)


# --- command line ------------------------------------------------------------------------


def cli_args(inputs: dict[str, Path], out: Path) -> list[str]:
    return [
        "--festivals", str(inputs["festivals_csv"]),
        "--aliases", str(inputs["aliases_csv"]),
        "--coords", str(inputs["coords_json"]),
        "--counties", str(inputs["counties_json"]),
        "--images", str(inputs["images_json"]),
        "--images-dir", str(inputs["images_dir"]),
        "--out", str(out),
    ]  # fmt: skip


def test_cli_writes_the_file_and_prints_the_ambiguity_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [
        festival_row("FE-001", name="甲音樂祭", aliases="共用"),
        festival_row("FE-002", name="乙音樂祭", aliases="共用", keep="N"),
    ]
    inputs = make_inputs(tmp_path, rows)
    out = tmp_path / "games" / "festivals" / "festivals.json"
    assert main(cli_args(inputs, out)) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "共用" in captured.out and "FE-001" in captured.out and "FE-002" in captured.out
    assert "2 festivals" in captured.out and "1 bonus" in captured.out
    result = build_with_report(**inputs)
    assert f"derived {result.derived} short answer(s); dropped {len(result.derived_dropped)}" in captured.out
    written = out.read_text(encoding="utf-8")
    assert written.endswith("\n") and "甲音樂祭" in written  # ensure_ascii=False
    assert json.loads(written) == build(**inputs)


def test_cli_prints_every_problem_and_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rows = [festival_row("FE-001", name="Alpha 測試祭"), festival_row("FE-002", name="乙音樂祭")]
    inputs = make_inputs(tmp_path, rows, extras={"FE-999": "x"}, points={"FE-002": TAITUNG})
    out = tmp_path / "festivals.json"
    assert main(cli_args(inputs, out)) == 1
    err = capsys.readouterr().err
    assert all(fid in err for fid in ("FE-001", "FE-002", "FE-999"))
    assert not out.exists()


def test_cli_reports_an_unreadable_input(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    inputs["coords_json"].unlink()
    assert main(cli_args(inputs, tmp_path / "festivals.json")) == 1
    assert "festival_coords.json" in capsys.readouterr().err


def test_cli_names_the_csv_that_is_not_saved_as_utf8(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    save_as_cp950(inputs["festivals_csv"])
    out = tmp_path / "festivals.json"
    assert main(cli_args(inputs, out)) == 1
    err = capsys.readouterr().err
    assert "festivals.csv" in err and "UTF-8" in err and "cannot read the inputs" not in err
    assert not out.exists()


def test_cli_does_not_report_a_bug_in_the_build_as_an_input_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(**_: Path) -> None:
        raise ValueError("a bug, not an input problem")

    monkeypatch.setattr("tools.build_festivals.build_with_report", broken)
    inputs = make_inputs(tmp_path, [festival_row()])
    with pytest.raises(ValueError, match="a bug"):
        main(cli_args(inputs, tmp_path / "festivals.json"))


def test_script_runs_directly_from_another_directory(tmp_path: Path) -> None:
    out = tmp_path / "festivals.json"
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--out", str(out)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        check=False,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert json.loads(out.read_text(encoding="utf-8")) == festivals_on_disk()


# --- wristband images --------------------------------------------------------------------


def image_entry(**overrides: object) -> dict[str, object]:
    return {
        "kind": "kv",
        "edition_year": 2026,
        "image_url": "https://example.com/a.jpg",
        "source_page": "https://example.com/a",
        **overrides,
    }


def set_images(inputs: dict[str, Path], entries: dict[str, object], files: tuple[str, ...] = ()) -> None:
    inputs["images_json"].write_text(json.dumps(entries), encoding="utf-8")
    for fid in files:
        (inputs["images_dir"] / f"{fid}.webp").write_bytes(b"RIFF....WEBP")


def image_problems(tmp_path: Path, entries: dict[str, object], files: tuple[str, ...]) -> list[str]:
    inputs = make_inputs(tmp_path, [festival_row("FE-001"), festival_row("FE-002", name="乙音樂祭")])
    set_images(inputs, entries, files)
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    return excinfo.value.problems


def test_image_fields_are_set_when_the_entry_and_the_file_exist(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [festival_row("FE-001"), festival_row("FE-002", name="乙音樂祭")])
    entries = {"FE-001": image_entry(pos="center 30%"), "FE-002": image_entry(kind="wristband")}
    set_images(inputs, entries, ("FE-001", "FE-002"))
    festivals = by_id(build(**inputs))
    assert (festivals["FE-001"]["image"], festivals["FE-001"]["image_pos"]) == ("img/FE-001.webp", "center 30%")
    assert (festivals["FE-002"]["image"], festivals["FE-002"]["image_pos"]) == ("img/FE-002.webp", None)


def test_festival_without_an_entry_gets_nulls(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [festival_row("FE-001"), festival_row("FE-002", name="乙音樂祭")])
    set_images(inputs, {"FE-001": image_entry()}, ("FE-001",))
    festival = by_id(build(**inputs))["FE-002"]
    assert (festival["image"], festival["image_pos"]) == (None, None)


def test_entry_without_a_file_fails_and_names_the_id_and_path(tmp_path: Path) -> None:
    problems = image_problems(tmp_path, {"FE-001": image_entry()}, ())
    assert len(problems) == 1 and "FE-001" in problems[0] and "FE-001.webp" in problems[0]


def test_entry_for_an_unknown_id_fails_and_names_it(tmp_path: Path) -> None:
    problems = image_problems(tmp_path, {"FE-999": image_entry()}, ("FE-999",))
    assert len(problems) == 1 and "FE-999" in problems[0] and "festival_images.json" in problems[0]


def test_file_without_an_entry_fails_and_names_it(tmp_path: Path) -> None:
    problems = image_problems(tmp_path, {}, ("FE-001",))
    assert len(problems) == 1 and "FE-001.webp" in problems[0]


@pytest.mark.parametrize("kind", ["poster", "", None, 3])
def test_bad_kind_fails_and_names_the_id(tmp_path: Path, kind: object) -> None:
    problems = image_problems(tmp_path, {"FE-001": image_entry(kind=kind)}, ("FE-001",))
    assert len(problems) == 1 and "FE-001" in problems[0] and "kind" in problems[0]


def test_every_image_problem_is_listed_together(tmp_path: Path) -> None:
    entries = {"FE-001": image_entry(kind="x"), "FE-002": image_entry(), "FE-999": image_entry()}
    assert len(image_problems(tmp_path, entries, ("FE-777",))) == 5


def test_missing_images_json_fails_and_names_the_file(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    inputs["images_json"].unlink()
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    assert len(excinfo.value.problems) == 1 and "festival_images.json" in excinfo.value.problems[0]


@pytest.mark.parametrize("content", [b"{not json", b"\xff\xfe\x00bad", b"[1, 2]"])
def test_unreadable_images_json_fails_and_names_the_file(tmp_path: Path, content: bytes) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    inputs["images_json"].write_bytes(content)
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    assert len(excinfo.value.problems) == 1 and "festival_images.json" in excinfo.value.problems[0]


def test_cli_reports_an_image_problem(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    inputs = make_inputs(tmp_path, [festival_row()])
    set_images(inputs, {"FE-001": image_entry()})
    out = tmp_path / "festivals.json"
    assert main(cli_args(inputs, out)) == 1
    assert "FE-001.webp" in capsys.readouterr().err and not out.exists()


# --- the checked-in file -----------------------------------------------------------------


def festivals_on_disk() -> list[Festival]:
    return json.loads(Path(OUT_JSON).read_text(encoding="utf-8"))


def reviewed_rows() -> list[dict[str, str]]:
    with Path(FESTIVALS_CSV).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def test_checked_in_file_matches_a_fresh_build() -> None:
    assert build() == festivals_on_disk(), (
        "games/festivals/festivals.json is out of date: run .venv/bin/python tools/build_festivals.py"
    )


def test_checked_in_file_has_every_reviewed_festival_with_the_right_flag() -> None:
    reviewed = reviewed_rows()
    on_disk = festivals_on_disk()
    assert [f["id"] for f in on_disk] == sorted(r["id"] for r in reviewed)
    assert {f["id"]: f["bonus"] for f in on_disk} == {r["id"]: r["keep"] == "N" for r in reviewed}
    assert sum(not f["bonus"] for f in on_disk) > 0


def test_every_answer_belongs_to_one_festival() -> None:
    seen = Counter(a for f in festivals_on_disk() for a in f["answers"])
    assert [a for a, n in seen.items() if n > 1] == []


def test_every_festival_has_normalized_answers_and_three_hints() -> None:
    for f in festivals_on_disk():
        assert f["answers"], f["id"]
        assert all(a and norm(a) == a for a in f["answers"]), f["id"]
        assert len(f["hints"]) == 3 and all(f["hints"]), f["id"]
        assert f["hints"][2] == f["venue"], f["id"]


def test_second_hint_shows_only_the_first_character_and_the_length() -> None:
    for f in festivals_on_disk():
        name, hint = f["name"], f["hints"][1]
        assert len(hint) == len(name), f["id"]
        assert hint[0] == name[0], f["id"]
        assert all(ch == "○" or ch.isspace() for ch in hint[1:]), f["id"]


def test_every_festival_image_is_a_file_in_img_or_null() -> None:
    for f in festivals_on_disk():
        if f["image"] is None:
            assert f["image_pos"] is None, f["id"]
        else:
            assert f["image"] == f"img/{f['id']}.webp", f["id"]
            assert (Path(OUT_JSON).parent / f["image"]).is_file(), f["id"]
