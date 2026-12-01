import csv
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tools.validate_review_lists import (
    CITIES,
    FESTIVAL_COLUMNS,
    LIVEHOUSE_COLUMNS,
    main,
    validate_festivals,
    validate_livehouses,
)

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests/fixtures/review"
SCRIPT = ROOT / "tools/validate_review_lists.py"
COUNTIES_JSON = ROOT / "games/universities/counties-10t.json"

EXPECTED_CITIES = (
    "臺北市", "新北市", "桃園市", "臺中市", "臺南市", "高雄市", "基隆市", "新竹市",
    "嘉義市", "新竹縣", "苗栗縣", "彰化縣", "南投縣", "雲林縣", "嘉義縣", "屏東縣",
    "宜蘭縣", "花蓮縣", "臺東縣", "澎湖縣", "金門縣", "連江縣",
)  # fmt: skip

LIVEHOUSE_BASE = {
    "id": "LH-001",
    "name": "Test Hall",
    "aliases": "Test|測試廳",
    "brand": "",
    "branch": "",
    "category": "livehouse",
    "city": "臺北市",
    "address": "Test Road 1",
    "evidence": "Seen on the official site.",
    "checked_on": "2026-11-02",
    "sources": "https://example.com/a|http://example.com/b",
    "uncertain": "N",
    "keep": "Y",
    "notes": "",
}

FESTIVAL_BASE = {
    "id": "FE-001",
    "name": "Test Fest",
    "aliases": "Test|測試祭",
    "genre": "rock",
    "main_venue": "Test Park",
    "city": "臺北市",
    "first_year": "2010",
    "last_year": "2020",
    "status": "ended",
    "sources": "https://example.com/a|http://example.com/b",
    "uncertain": "N",
    "keep": "Y",
    "notes": "",
}

LOCATION = re.compile(r"^line (\d+)(?:: column '([a-z_]+)')?: ")


def locations(errors: list[str]) -> set[tuple[int, str | None]]:
    """Return {(line, column)} for every error; column is None for row-level errors."""
    found: set[tuple[int, str | None]] = set()
    for error in errors:
        match = LOCATION.match(error)
        assert match, f"error does not start with a line number: {error!r}"
        found.add((int(match.group(1)), match.group(2)))
    return found


def write_csv(
    path: Path,
    columns: tuple[str, ...],
    rows: list[dict[str, str]],
    *,
    encoding: str = "utf-8",
    lineterminator: str = "\n",
) -> Path:
    with path.open("w", encoding=encoding, newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator=lineterminator)
        writer.writeheader()
        writer.writerows(rows)
    return path


def livehouse_row(**overrides: str) -> dict[str, str]:
    return {**LIVEHOUSE_BASE, **overrides}


def festival_row(**overrides: str) -> dict[str, str]:
    return {**FESTIVAL_BASE, **overrides}


def check_livehouses(tmp_path: Path, *rows: dict[str, str]) -> list[str]:
    return validate_livehouses(write_csv(tmp_path / "livehouses.csv", LIVEHOUSE_COLUMNS, list(rows)))


def check_festivals(tmp_path: Path, *rows: dict[str, str]) -> list[str]:
    return validate_festivals(write_csv(tmp_path / "festivals.csv", FESTIVAL_COLUMNS, list(rows)))


# --- constants ---------------------------------------------------------------------------


def test_city_list_is_pinned_to_the_22_names() -> None:
    assert CITIES == EXPECTED_CITIES
    assert len(set(CITIES)) == 22


def test_city_list_matches_the_county_map() -> None:
    topo = json.loads(COUNTIES_JSON.read_text(encoding="utf-8"))
    names = {g["properties"]["COUNTYNAME"].replace("台", "臺") for g in topo["objects"]["counties"]["geometries"]}
    assert names == set(CITIES)


def test_column_names_are_the_agreed_format() -> None:
    assert LIVEHOUSE_COLUMNS == tuple(
        "id,name,aliases,brand,branch,category,city,address,evidence,checked_on,sources,uncertain,keep,notes".split(",")
    )
    assert FESTIVAL_COLUMNS == tuple(
        "id,name,aliases,genre,main_venue,city,first_year,last_year,status,sources,uncertain,keep,notes".split(",")
    )


# --- fixtures ----------------------------------------------------------------------------


def test_ok_fixtures_pass() -> None:
    assert validate_livehouses(FIXTURES / "livehouses_ok.csv") == []
    assert validate_festivals(FIXTURES / "festivals_ok.csv") == []


def test_review_lists_in_data_pass() -> None:
    assert validate_livehouses(ROOT / "data/review/livehouses.csv") == []
    assert validate_festivals(ROOT / "data/review/festivals.csv") == []


def test_excel_style_save_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Excel (zh-TW) writes a BOM, CRLF line ends, and 2026/11/2 for 2026-11-02.
    row = livehouse_row(checked_on="2026/11/2")
    path = write_csv(tmp_path / "livehouses.csv", LIVEHOUSE_COLUMNS, [row], encoding="utf-8-sig", lineterminator="\r\n")
    assert main([str(path)]) == 0
    assert capsys.readouterr().err == ""


def test_slash_date_that_is_not_real_is_named_in_the_message(tmp_path: Path) -> None:
    (error,) = check_livehouses(tmp_path, livehouse_row(checked_on="2026/02/30"))
    assert "'2026/02/30'" in error and "not a real calendar date" in error
    assert "YYYY-MM-DD" in error and "YYYY/M/D" in error


LIVEHOUSES_BAD_EXPECTED = {
    (3, "id"),
    (4, "category"),
    (5, "city"),
    (6, "city"),
    (7, "checked_on"),
    (8, "checked_on"),
    (9, "sources"),
    (10, "sources"),
    (11, "uncertain"),
    (12, "keep"),
    (13, "branch"),
    (14, "name"),
    (15, "aliases"),
    (16, "name"),
    (17, None),
    (18, "name"),
    (19, "id"),
    (20, "aliases"),
    (21, "name"),  # bare brand Brandx, which two rows share
    (22, "name"),
    (23, "sources"),
    (24, "keep"),
    (26, "uncertain"),
    (27, "aliases"),  # alias is the bare brand Legacy, which three rows share
    (28, "branch"),  # Legacy + Tera is the alias of line 30
    (29, "branch"),  # Legacy + TAIPEI repeats line 27
    (31, "name"),  # bare brand Zed, which two rows share
}

FESTIVALS_BAD_EXPECTED = {
    (3, "id"),
    (4, "genre"),
    (5, "first_year"),
    (6, "last_year"),
    (7, "first_year"),
    (8, "last_year"),
    (9, "status"),
    (10, "status"),
    (11, "city"),
    (12, "sources"),
    (13, "uncertain"),
    (14, "keep"),
    (15, "name"),
    (16, "aliases"),
    (17, "last_year"),
    (18, "status"),
    (21, "sources"),
}


def test_livehouses_bad_fixture_reports_every_rule_and_nothing_else() -> None:
    errors = validate_livehouses(FIXTURES / "livehouses_bad.csv")
    assert locations(errors) == LIVEHOUSES_BAD_EXPECTED


def test_festivals_bad_fixture_reports_every_rule_and_nothing_else() -> None:
    errors = validate_festivals(FIXTURES / "festivals_bad.csv")
    assert locations(errors) == FESTIVALS_BAD_EXPECTED


def test_errors_are_ordered_by_line_number() -> None:
    for validate, name in ((validate_livehouses, "livehouses_bad.csv"), (validate_festivals, "festivals_bad.csv")):
        lines = [int(LOCATION.match(e).group(1)) for e in validate(FIXTURES / name)]  # type: ignore[union-attr]
        assert lines == sorted(lines)


def test_messages_say_what_is_wrong() -> None:
    errors = validate_livehouses(FIXTURES / "livehouses_bad.csv")

    def message(line: int, column: str) -> str:
        (found,) = [e for e in errors if e.startswith(f"line {line}: column '{column}':")]
        return found

    assert "LH-001" in message(3, "id") and "line 2" in message(3, "id")
    assert "club" in message(4, "category")
    assert "臺" in message(5, "city") and "台北市" in message(5, "city")
    assert "YYYY-MM-DD" in message(7, "checked_on") and "YYYY/M/D" in message(7, "checked_on")
    assert "2026-02-30" in message(8, "checked_on")
    assert "YYYY-MM-DD" in message(8, "checked_on") and "YYYY/M/D" in message(8, "checked_on")
    assert "brand" in message(13, "branch")
    assert "line 2" in message(14, "name") and "Alpha Hall" in message(14, "name")
    assert "line 2" in message(16, "name")
    assert "empty" in message(20, "aliases")
    assert "ftp://example.com/x" in message(23, "sources")
    assert "bare brand" in message(27, "aliases") and "LegacyTaipei" in message(27, "aliases")
    assert "lines 27, 28, 29" in message(27, "aliases")
    assert "Legacy Tera" in message(28, "branch") and "aliases on line 30" in message(28, "branch")
    assert "line 27" in message(29, "branch")
    assert "ZedA" in message(31, "name")


# --- livehouses: one violation per rule --------------------------------------------------


@pytest.mark.parametrize(
    ("override", "column"),
    [
        ({"id": ""}, "id"),
        ({"name": ""}, "name"),
        ({"name": "   "}, "name"),
        ({"aliases": "Test||Other"}, "aliases"),
        ({"aliases": "Test|"}, "aliases"),
        ({"aliases": "|"}, "aliases"),
        ({"category": ""}, "category"),
        ({"category": "club"}, "category"),
        ({"category": "Livehouse"}, "category"),
        ({"city": ""}, "city"),
        ({"city": "台北市"}, "city"),
        ({"city": "臺北"}, "city"),
        ({"city": "Taipei"}, "city"),
        ({"city": " 臺北市"}, "city"),
        ({"checked_on": ""}, "checked_on"),
        ({"checked_on": "2026.11.02"}, "checked_on"),
        ({"checked_on": "2026-1-2"}, "checked_on"),
        ({"checked_on": "2026/02/30"}, "checked_on"),
        ({"checked_on": "2026/2/30"}, "checked_on"),
        ({"checked_on": "2026/13/1"}, "checked_on"),
        ({"checked_on": "2026/0/5"}, "checked_on"),
        ({"checked_on": "2026/1/32"}, "checked_on"),
        ({"checked_on": "2026/1/"}, "checked_on"),
        ({"checked_on": "2026/1/5/"}, "checked_on"),
        ({"checked_on": "2026/001/5"}, "checked_on"),
        ({"checked_on": "26/1/5"}, "checked_on"),
        ({"checked_on": "2026-11/02"}, "checked_on"),
        ({"checked_on": "２０２６/1/5"}, "checked_on"),
        ({"checked_on": "2026/1/5 "}, "checked_on"),
        ({"checked_on": "20261102"}, "checked_on"),
        ({"checked_on": "２０２６-11-02"}, "checked_on"),
        ({"checked_on": "2026-13-01"}, "checked_on"),
        ({"checked_on": "2026-02-30"}, "checked_on"),
        ({"checked_on": "2026-11-02T00:00"}, "checked_on"),
        ({"sources": ""}, "sources"),
        ({"sources": "example.com"}, "sources"),
        ({"sources": "ftp://example.com/x"}, "sources"),
        ({"sources": "https://"}, "sources"),
        ({"sources": "https://example.com/a|"}, "sources"),
        ({"sources": "https://example.com/a|oops"}, "sources"),
        ({"sources": "https://example.com/a b"}, "sources"),
        ({"uncertain": ""}, "uncertain"),
        ({"uncertain": "y"}, "uncertain"),
        ({"uncertain": "Y "}, "uncertain"),
        ({"uncertain": "yes"}, "uncertain"),
        ({"keep": ""}, "keep"),
        ({"keep": "n"}, "keep"),
        ({"keep": "1"}, "keep"),
        ({"brand": "Test Hall"}, "branch"),
        ({"brand": "Test Hall", "branch": "  "}, "branch"),
    ],
)
def test_livehouse_single_violation_is_reported_on_that_line_and_column(
    tmp_path: Path, override: dict[str, str], column: str
) -> None:
    errors = check_livehouses(tmp_path, livehouse_row(**override))
    assert locations(errors) == {(2, column)}


@pytest.mark.parametrize(
    "override",
    [
        {"aliases": ""},
        {"notes": "free text, with commas | and bars"},
        {"address": "", "evidence": ""},
        {"brand": "Test Hall", "branch": "Taipei"},
        {"brand": "", "branch": "Taipei"},
        {"checked_on": "2024-02-29"},
        # Excel (zh-TW) saves 2026-11-02 as 2026/11/2; the month and day may keep a leading zero.
        {"checked_on": "2026/11/2"},
        {"checked_on": "2026/1/5"},
        {"checked_on": "2026/11/02"},
        {"checked_on": "2026/02/03"},
        {"checked_on": "2024/2/29"},
        {"sources": "HTTP://example.com/Upper"},
        {"sources": "https://example.com/a?b=1&c=2#frag"},
        {"uncertain": "Y", "keep": "N"},
        *({"category": c} for c in ("livehouse", "large_venue", "arena", "bar")),
        *({"city": c} for c in EXPECTED_CITIES),
    ],
)
def test_livehouse_valid_variants_pass(tmp_path: Path, override: dict[str, str]) -> None:
    assert check_livehouses(tmp_path, livehouse_row(**override)) == []


# --- festivals: one violation per rule ---------------------------------------------------


@pytest.mark.parametrize(
    ("override", "column"),
    [
        ({"id": ""}, "id"),
        ({"name": ""}, "name"),
        ({"aliases": "a||b"}, "aliases"),
        ({"genre": ""}, "genre"),
        ({"genre": "metal"}, "genre"),
        ({"genre": "Rock"}, "genre"),
        ({"city": "台中市"}, "city"),
        ({"city": "Hualien"}, "city"),
        ({"first_year": ""}, "first_year"),
        ({"first_year": "abc"}, "first_year"),
        ({"first_year": "2014.0"}, "first_year"),
        ({"first_year": "1979"}, "first_year"),
        ({"first_year": "2027", "last_year": "2026"}, "first_year"),
        ({"first_year": "２０１０"}, "first_year"),
        ({"last_year": ""}, "last_year"),
        ({"last_year": "xx"}, "last_year"),
        ({"last_year": "2027"}, "last_year"),
        ({"last_year": "1979", "first_year": "1980"}, "last_year"),
        ({"first_year": "2015", "last_year": "2014"}, "last_year"),
        ({"status": ""}, "status"),
        ({"status": "cancelled"}, "status"),
        ({"status": "Active"}, "status"),
        ({"status": "active", "first_year": "2010", "last_year": "2023"}, "status"),
        ({"status": "active", "first_year": "2010", "last_year": "2010"}, "status"),
        ({"sources": ""}, "sources"),
        ({"sources": "www.example.com"}, "sources"),
        ({"uncertain": "maybe"}, "uncertain"),
        ({"keep": ""}, "keep"),
    ],
)
def test_festival_single_violation_is_reported_on_that_line_and_column(
    tmp_path: Path, override: dict[str, str], column: str
) -> None:
    errors = check_festivals(tmp_path, festival_row(**override))
    assert locations(errors) == {(2, column)}


@pytest.mark.parametrize(
    "override",
    [
        {"aliases": "", "main_venue": "", "notes": ""},
        {"first_year": "1980", "last_year": "1980"},
        {"first_year": "1980", "last_year": "2026", "status": "ended"},
        {"first_year": "2026", "last_year": "2026", "status": "active"},
        {"first_year": "2020", "last_year": "2024", "status": "active"},
        {"first_year": "2010", "last_year": "2023", "status": "ended"},
        *({"genre": g} for g in ("rock", "indie", "electronic", "jazz", "indigenous", "pop", "hiphop", "mixed", "other")),
        *({"city": c} for c in EXPECTED_CITIES),
    ],
)
def test_festival_valid_variants_pass(tmp_path: Path, override: dict[str, str]) -> None:
    assert check_festivals(tmp_path, festival_row(**override)) == []


def test_festival_active_rule_message_names_last_year(tmp_path: Path) -> None:
    errors = check_festivals(tmp_path, festival_row(status="active", last_year="2023"))
    assert len(errors) == 1
    assert "last_year" in errors[0] and "2023" in errors[0] and "2024" in errors[0]


def test_festival_year_order_message_names_both_years(tmp_path: Path) -> None:
    errors = check_festivals(tmp_path, festival_row(first_year="2015", last_year="2014"))
    assert len(errors) == 1
    assert "first_year" in errors[0] and "2015" in errors[0] and "2014" in errors[0]


def test_festival_cross_checks_only_use_valid_years(tmp_path: Path) -> None:
    # first_year 1979 is out of range, last_year 2000 is a valid year but too early for "active".
    errors = check_festivals(tmp_path, festival_row(status="active", first_year="1979", last_year="2000"))
    assert locations(errors) == {(2, "first_year"), (2, "status")}
    # last_year is not a number, so neither the order check nor the "active" check can run.
    errors = check_festivals(tmp_path, festival_row(status="active", last_year="abc"))
    assert locations(errors) == {(2, "last_year")}


# --- duplicate ids and names -------------------------------------------------------------


def test_duplicate_id_is_reported_on_the_later_line(tmp_path: Path) -> None:
    errors = check_livehouses(tmp_path, livehouse_row(), livehouse_row(name="Other Hall", aliases=""))
    assert locations(errors) == {(3, "id")}
    assert "line 2" in errors[0]


def test_duplicate_id_ignores_surrounding_spaces(tmp_path: Path) -> None:
    errors = check_festivals(tmp_path, festival_row(), festival_row(id="FE-001 ", name="Other", aliases=""))
    assert locations(errors) == {(3, "id")}


@pytest.mark.parametrize(
    ("first", "second", "column"),
    [
        ({}, {"name": "test hall", "aliases": ""}, "name"),
        ({}, {"name": "TEST  HALL", "aliases": ""}, "name"),
        ({}, {"name": "T e s t H a l l", "aliases": ""}, "name"),
        ({}, {"name": "Test", "aliases": ""}, "name"),
        ({}, {"name": "Other", "aliases": "測試廳"}, "aliases"),
        ({}, {"name": "Other", "aliases": "Nope|TEST"}, "aliases"),
        ({"name": "台北館", "aliases": ""}, {"name": "臺北館", "aliases": ""}, "name"),
        ({"name": "Café", "aliases": ""}, {"name": "cafe", "aliases": ""}, "name"),
        ({"name": "Ｔest Ｈall", "aliases": ""}, {"name": "test hall", "aliases": ""}, "name"),
        # Branches of one brand are told apart by their names, so the same name is still a clash.
        (
            {"brand": "Brandx", "branch": "East", "name": "Brandx East", "aliases": ""},
            {"id": "LH-002", "brand": "Brandx", "branch": "West", "name": "Brandx East", "aliases": ""},
            "name",
        ),
    ],
)
def test_livehouse_name_and_alias_clashes_use_textnorm(
    tmp_path: Path, first: dict[str, str], second: dict[str, str], column: str
) -> None:
    errors = check_livehouses(tmp_path, livehouse_row(**first), livehouse_row(**{"id": "LH-002", **second}))
    assert locations(errors) == {(3, column)}
    assert "line 2" in errors[0]


def test_festival_name_and_alias_clashes_are_checked_too(tmp_path: Path) -> None:
    errors = check_festivals(
        tmp_path,
        festival_row(),
        festival_row(id="FE-002", name="TEST FEST", aliases=""),
        festival_row(id="FE-003", name="Third", aliases="測試祭"),
    )
    assert locations(errors) == {(3, "name"), (4, "aliases")}


def test_name_repeated_inside_one_row_is_not_a_clash(tmp_path: Path) -> None:
    row = livehouse_row(name="Test Hall", aliases="Test Hall|test hall|TestHall|Test  Hall")
    assert check_livehouses(tmp_path, row) == []


def test_different_branches_with_distinct_names_pass(tmp_path: Path) -> None:
    rows = [
        livehouse_row(id="LH-001", name="Legacy Taipei", aliases="", brand="Legacy", branch="Taipei"),
        livehouse_row(id="LH-002", name="Legacy MAX", aliases="", brand="Legacy", branch="MAX"),
    ]
    assert check_livehouses(tmp_path, *rows) == []


def test_a_clash_with_the_first_owner_is_reported_for_every_later_row(tmp_path: Path) -> None:
    rows = [
        livehouse_row(),
        livehouse_row(id="LH-002", name="test hall", aliases=""),
        livehouse_row(id="LH-003", name="TESTHALL", aliases=""),
    ]
    errors = check_livehouses(tmp_path, *rows)
    assert locations(errors) == {(3, "name"), (4, "name")}
    assert all("line 2" in e for e in errors)


# --- chain venues: bare brand and brand+branch answer keys -------------------------------


def chain(*branches: str, brand: str = "Legacy", aliases: str = "") -> list[dict[str, str]]:
    """One row per branch of a chain; each row is named "<brand> <branch>"."""
    return [
        livehouse_row(id=f"LH-{number:03d}", name=f"{brand} {branch}", aliases=aliases, brand=brand, branch=branch)
        for number, branch in enumerate(branches, start=1)
    ]


@pytest.mark.parametrize("bare", ["Legacy", "legacy", "LEGACY", "  Legacy ", "Leg acy"])
def test_bare_brand_as_alias_of_a_multi_branch_brand_is_reported(tmp_path: Path, bare: str) -> None:
    first, second = chain("Taipei", "Tera")
    first["aliases"] = f"Taipei Hall|{bare}"
    errors = check_livehouses(tmp_path, first, second)
    assert locations(errors) == {(2, "aliases")}
    assert "bare brand" in errors[0] and "lines 2, 3" in errors[0]
    assert "brand+branch" in errors[0] and "LegacyTaipei" in errors[0]


def test_bare_brand_as_name_of_a_multi_branch_brand_is_reported(tmp_path: Path) -> None:
    first, second = chain("Taipei", "Tera")
    second["name"] = "Legacy"
    errors = check_livehouses(tmp_path, first, second)
    assert locations(errors) == {(3, "name")}
    assert "LegacyTera" in errors[0]  # the hint uses the row's own brand+branch


@pytest.mark.parametrize(
    ("override", "column"),
    [
        ({"name": "Legacy"}, "name"),
        ({"aliases": "LEGACY"}, "aliases"),
        ({"name": "Legacy", "brand": "Elsewhere", "branch": "One"}, "name"),
        ({"aliases": "legacy", "brand": "Elsewhere", "branch": "One"}, "aliases"),
    ],
)
def test_bare_brand_is_reported_on_a_row_of_another_brand_or_no_brand(
    tmp_path: Path, override: dict[str, str], column: str
) -> None:
    third = livehouse_row(id="LH-003", **override)
    errors = check_livehouses(tmp_path, *chain("Taipei", "Tera"), third)
    assert locations(errors) == {(4, column)}
    assert "LegacyTaipei" in errors[0]  # no own Legacy branch to copy, so the first branch is the example


def test_bare_brand_is_reported_once_per_column(tmp_path: Path) -> None:
    first, second = chain("Taipei", "Tera")
    first["name"], first["aliases"] = "Legacy", "LEGACY|legacy"
    errors = check_livehouses(tmp_path, first, second)
    assert locations(errors) == {(2, "name"), (2, "aliases")}
    assert len(errors) == 2


def test_bare_brand_stays_allowed_for_a_brand_with_one_branch(tmp_path: Path) -> None:
    (only,) = chain("Taipei")
    only["name"], only["aliases"] = "Legacy", "legacy|Legacy Taipei"
    elsewhere = livehouse_row(id="LH-002", name="Solo", aliases="", brand="Solo", branch="One")
    assert check_livehouses(tmp_path, only, elsewhere) == []


def test_branches_are_grouped_by_normalised_brand(tmp_path: Path) -> None:
    first = livehouse_row(id="LH-001", name="Legacy", aliases="", brand="Legacy", branch="Taipei")
    second = livehouse_row(id="LH-002", name="Second", aliases="", brand="LEGACY ", branch="Tera")
    assert locations(check_livehouses(tmp_path, first, second)) == {(2, "name")}


@pytest.mark.parametrize("repeat", ["Taipei", "TAIPEI", "Tai pei", " taipei "])
def test_duplicate_brand_plus_branch_is_reported_on_the_later_row(tmp_path: Path, repeat: str) -> None:
    first = livehouse_row(id="LH-001", name="First Hall", aliases="", brand="Legacy", branch="Taipei")
    second = livehouse_row(id="LH-002", name="Second Hall", aliases="", brand="legacy", branch=repeat)
    errors = check_livehouses(tmp_path, first, second)
    assert locations(errors) == {(3, "branch")}
    assert "line 2" in errors[0] and "brand+branch" in errors[0]


@pytest.mark.parametrize("column", ["name", "aliases"])
def test_brand_plus_branch_colliding_with_another_rows_name_or_alias_is_reported(tmp_path: Path, column: str) -> None:
    chain_row = livehouse_row(id="LH-001", name="Tera Hall", aliases="", brand="Legacy", branch="Tera")
    other = livehouse_row(id="LH-002", name="Other Hall", aliases="")
    other[column] = "Legacy Tera"
    errors = check_livehouses(tmp_path, chain_row, other)
    assert locations(errors) == {(2, "branch")}
    assert f"{column} on line 3" in errors[0] and "Legacy Tera" in errors[0]


def test_brand_plus_branch_may_equal_the_rows_own_name_or_alias(tmp_path: Path) -> None:
    own_name = livehouse_row(id="LH-001", name="Legacy Taipei", aliases="", brand="Legacy", branch="Taipei")
    own_alias = livehouse_row(id="LH-002", name="Tera Hall", aliases="LegacyTera", brand="Legacy", branch="Tera")
    assert check_livehouses(tmp_path, own_name, own_alias) == []


def test_a_chain_row_that_claims_its_key_reports_the_other_row_once(tmp_path: Path) -> None:
    chain_row = livehouse_row(id="LH-001", name="Legacy Tera", aliases="", brand="Legacy", branch="Tera")
    other = livehouse_row(id="LH-002", name="legacy tera", aliases="")
    errors = check_livehouses(tmp_path, chain_row, other)
    assert locations(errors) == {(3, "name")}
    assert len(errors) == 1


def test_three_rows_with_a_bare_brand_alias_and_a_repeated_branch_report_both(tmp_path: Path) -> None:
    rows = [
        livehouse_row(id="LH-001", name="Legacy Taipei", aliases="Legacy", brand="Legacy", branch="Taipei"),
        livehouse_row(id="LH-002", name="Legacy Tera", aliases="", brand="Legacy", branch="Tera"),
        livehouse_row(id="LH-003", name="Legacy Annex", aliases="", brand="Legacy", branch="TAIPEI"),
    ]
    errors = check_livehouses(tmp_path, *rows)
    assert locations(errors) == {(2, "aliases"), (4, "branch")}


def test_brand_rules_do_not_apply_to_festivals(tmp_path: Path) -> None:
    rows = [festival_row(), festival_row(id="FE-002", name="Second", aliases="")]
    assert check_festivals(tmp_path, *rows) == []


# --- file shape --------------------------------------------------------------------------


def test_utf8_bom_is_accepted(tmp_path: Path) -> None:
    path = write_csv(tmp_path / "livehouses.csv", LIVEHOUSE_COLUMNS, [livehouse_row()], encoding="utf-8-sig")
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert validate_livehouses(path) == []


def test_crlf_line_endings_are_accepted_and_line_numbers_stay_right(tmp_path: Path) -> None:
    rows = [livehouse_row(), livehouse_row(id="LH-002", name="Other", aliases="", keep="maybe")]
    path = write_csv(tmp_path / "livehouses.csv", LIVEHOUSE_COLUMNS, rows, lineterminator="\r\n")
    assert locations(validate_livehouses(path)) == {(3, "keep")}


def test_blank_lines_are_skipped_but_still_counted(tmp_path: Path) -> None:
    path = tmp_path / "festivals.csv"
    write_csv(path, FESTIVAL_COLUMNS, [festival_row(), festival_row(id="FE-002", name="Other", aliases="", keep="x")])
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join([lines[0], "", lines[1], "", "", lines[2]]) + "\n", encoding="utf-8")
    assert locations(validate_festivals(path)) == {(6, "keep")}


def test_line_numbers_count_the_physical_lines_of_multi_line_fields(tmp_path: Path) -> None:
    rows = [
        livehouse_row(notes="first line\nsecond line\nthird line"),
        livehouse_row(id="LH-002", name="Other", aliases="", keep="x"),
    ]
    assert locations(check_livehouses(tmp_path, *rows)) == {(5, "keep")}


def test_a_row_with_too_few_fields_is_a_row_error(tmp_path: Path) -> None:
    path = write_csv(tmp_path / "livehouses.csv", LIVEHOUSE_COLUMNS, [livehouse_row()])
    with path.open("a", encoding="utf-8") as handle:
        handle.write("LH-002,Other\n")
    errors = validate_livehouses(path)
    assert locations(errors) == {(3, None)}
    assert "expected 14 fields but found 2" in errors[0]


def test_a_row_with_too_many_fields_is_a_row_error(tmp_path: Path) -> None:
    path = write_csv(tmp_path / "festivals.csv", FESTIVAL_COLUMNS, [festival_row()])
    with path.open("a", encoding="utf-8") as handle:
        handle.write(",".join([*festival_row(id="FE-002", name="Other", aliases="").values(), "stray"]) + "\n")
    errors = validate_festivals(path)
    assert locations(errors) == {(3, None)}
    assert "expected 13 fields but found 14" in errors[0]


def test_an_all_empty_row_is_reported_once(tmp_path: Path) -> None:
    path = tmp_path / "festivals.csv"
    write_csv(path, FESTIVAL_COLUMNS, [festival_row()])
    with path.open("a", encoding="utf-8") as handle:
        handle.write("," * (len(FESTIVAL_COLUMNS) - 1) + "\n")
    errors = validate_festivals(path)
    assert locations(errors) == {(3, None)}
    assert "empty" in errors[0]


def test_header_only_file_passes(tmp_path: Path) -> None:
    assert check_livehouses(tmp_path) == []


def test_empty_file_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "livehouses.csv"
    path.write_text("", encoding="utf-8")
    assert locations(validate_livehouses(path)) == {(1, None)}


def test_missing_header_column_is_reported(tmp_path: Path) -> None:
    columns = tuple(c for c in LIVEHOUSE_COLUMNS if c != "keep")
    rows = [{k: v for k, v in livehouse_row(city="火星市").items() if k != "keep"}]
    path = write_csv(tmp_path / "livehouses.csv", columns, rows)
    errors = validate_livehouses(path)
    # Only the header problem is reported: rows cannot be read by name without it.
    assert locations(errors) == {(1, "keep")}
    assert "missing" in errors[0]


def test_unknown_and_repeated_header_columns_are_reported(tmp_path: Path) -> None:
    path = tmp_path / "festivals.csv"
    header = [*FESTIVAL_COLUMNS, "citty", "city"]
    path.write_text(",".join(header) + "\n", encoding="utf-8")
    assert locations(validate_festivals(path)) == {(1, "citty"), (1, "city")}


def test_column_order_does_not_matter(tmp_path: Path) -> None:
    columns = tuple(reversed(FESTIVAL_COLUMNS))
    path = write_csv(tmp_path / "festivals.csv", columns, [festival_row()])
    assert validate_festivals(path) == []
    bad = write_csv(tmp_path / "festivals_bad.csv", columns, [festival_row(city="火星市")])
    assert locations(validate_festivals(bad)) == {(2, "city")}


def test_invalid_utf8_is_reported_with_its_line(tmp_path: Path) -> None:
    path = tmp_path / "livehouses.csv"
    write_csv(path, LIVEHOUSE_COLUMNS, [livehouse_row(), livehouse_row(id="LH-002")])
    path.write_bytes(path.read_bytes().replace(b"LH-002", b"LH-\xff02"))
    errors = validate_livehouses(path)
    assert locations(errors) == {(3, None)}
    assert "UTF-8" in errors[0]


def test_a_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        validate_livehouses(tmp_path / "nope.csv")


# --- command line ------------------------------------------------------------------------


def test_cli_passes_both_ok_fixtures(capsys: pytest.CaptureFixture[str]) -> None:
    ok = [str(FIXTURES / "livehouses_ok.csv"), str(FIXTURES / "festivals_ok.csv")]
    assert main(ok) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.count("OK") == 2
    assert "5 rows" in captured.out and "9 rows" in captured.out


def test_cli_prints_every_error_with_the_file_name_and_exits_1(capsys: pytest.CaptureFixture[str]) -> None:
    bad_lh, bad_fe = FIXTURES / "livehouses_bad.csv", FIXTURES / "festivals_bad.csv"
    assert main([str(bad_lh), str(bad_fe)]) == 1
    captured = capsys.readouterr()
    err_lines = captured.err.splitlines()
    assert len(err_lines) == len(validate_livehouses(bad_lh)) + len(validate_festivals(bad_fe))
    assert f"{bad_lh}: line 3: column 'id':" in err_lines[0]
    assert any(line.startswith(f"{bad_fe}: line 4: column 'genre':") for line in err_lines)
    assert "error" in captured.out


def test_cli_checks_every_file_even_after_a_failure(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(FIXTURES / "livehouses_bad.csv"), str(FIXTURES / "festivals_ok.csv")]) == 1
    assert "festivals_ok.csv: 9 rows, OK" in capsys.readouterr().out


def test_cli_picks_the_list_type_from_the_file_name(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_csv(tmp_path / "livehouses-north.csv", LIVEHOUSE_COLUMNS, [livehouse_row()])
    write_csv(tmp_path / "festivals-b.csv", FESTIVAL_COLUMNS, [festival_row()])
    assert main([str(tmp_path / "livehouses-north.csv"), str(tmp_path / "festivals-b.csv")]) == 0
    # A festivals file named like a livehouses file is validated as livehouses and fails on its header.
    write_csv(tmp_path / "livehouses_mixed_up.csv", FESTIVAL_COLUMNS, [festival_row()])
    assert main([str(tmp_path / "livehouses_mixed_up.csv")]) == 1
    assert "column 'brand'" in capsys.readouterr().err


def test_cli_rejects_a_file_name_it_cannot_classify(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write_csv(tmp_path / "venues.csv", LIVEHOUSE_COLUMNS, [livehouse_row()])
    assert main([str(path)]) == 1
    err = capsys.readouterr().err
    assert "venues.csv" in err and "livehouses" in err and "festivals" in err


def test_cli_reports_an_unreadable_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path / "livehouses.csv")]) == 1
    assert "cannot read" in capsys.readouterr().err


def test_cli_without_arguments_is_a_usage_error() -> None:
    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == 2


def test_script_runs_directly_from_another_directory(tmp_path: Path) -> None:
    def run(*files: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *files],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            check=False,
        )

    ok = run(str(FIXTURES / "livehouses_ok.csv"), str(FIXTURES / "festivals_ok.csv"))
    assert (ok.returncode, ok.stderr) == (0, "")
    bad = run(str(FIXTURES / "festivals_bad.csv"))
    assert bad.returncode == 1
    assert "line 3: column 'id':" in bad.stderr
