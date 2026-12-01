import csv
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tools.build_livehouses import (
    CATEGORY_LABELS,
    BuildError,
    build,
    build_with_report,
    find_district,
    main,
    make_hints,
)
from tools.validate_review_lists import LIVEHOUSE_COLUMNS

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools/build_livehouses.py"
COUNTIES_JSON = ROOT / "games/universities/counties-10t.json"

Venue = dict[str, Any]

# (lat, lon) points that lie well inside the named county or city.
TAIPEI = (25.0339, 121.5645)
TAICHUNG = (24.1477, 120.6736)
TAITUNG = (22.7583, 121.1444)

ROW_BASE = {
    "id": "LH-001",
    "name": "測試場",
    "aliases": "",
    "brand": "",
    "branch": "",
    "category": "livehouse",
    "city": "臺北市",
    "address": "臺北市中正區八德路一段1號",
    "evidence": "x",
    "checked_on": "2026-11-02",
    "sources": "https://example.com/a",
    "uncertain": "N",
    "keep": "Y",
    "notes": "",
}


def lh_row(lid: str = "LH-001", **overrides: str) -> dict[str, str]:
    return {**ROW_BASE, "id": lid, **overrides}


def write_csv(path: Path, rows: list[dict[str, str]]) -> Path:
    # Same shape as the reviewed list: a BOM and CRLF line ends (what Excel writes).
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=LIVEHOUSE_COLUMNS, lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)
    return path


def make_inputs(
    tmp_path: Path,
    rows: list[dict[str, str]],
    *,
    points: dict[str, tuple[float, float]] | None = None,
    extra_coords: dict[str, object] | None = None,
) -> dict[str, Path]:
    """Write small input files; every row gets a "venue" point in Taipei unless points says otherwise."""
    coords: dict[str, object] = {
        row["id"]: {"lat": lat, "lon": lon, "precision": "venue", "source": "test"}
        for row in rows
        for lat, lon in [(points or {}).get(row["id"], TAIPEI)]
    }
    coords.update(extra_coords or {})
    coords_json = tmp_path / "livehouse_coords.json"
    coords_json.write_text(json.dumps(coords), encoding="utf-8")
    return {
        "livehouses_csv": write_csv(tmp_path / "livehouses.csv", rows),
        "coords_json": coords_json,
        "counties_json": COUNTIES_JSON,
    }


def run_build(tmp_path: Path, rows: list[dict[str, str]], **kwargs: Any) -> list[Venue]:
    return build(**make_inputs(tmp_path, rows, **kwargs))["venues"]


def failure(tmp_path: Path, rows: list[dict[str, str]], **kwargs: Any) -> list[str]:
    """Run a build that must fail and return its problems."""
    with pytest.raises(BuildError) as excinfo:
        build(**make_inputs(tmp_path, rows, **kwargs))
    return excinfo.value.problems


def by_id(venues: list[Venue]) -> dict[str, Venue]:
    return {str(v["id"]): v for v in venues}


def legacy_rows() -> list[dict[str, str]]:
    return [
        lh_row("LH-001", name="Legacy Taipei", brand="Legacy", branch="Taipei"),
        lh_row("LH-002", name="Legacy MAX", aliases="信義劇場 Legacy MAX", brand="Legacy", branch="MAX"),
        lh_row("LH-003", name="泰拉廳", brand="Legacy", branch="Tera"),
    ]


# --- hints and district ------------------------------------------------------------------


def test_hint_texts(tmp_path: Path) -> None:
    rows = [
        lh_row("LH-001", name="Legacy mini @ amba", aliases="Legacy mini", category="livehouse", city="臺北市",
               address="臺北市萬華區武昌街二段77號5樓"),
        lh_row("LH-002", name="海馬207 音樂藝文餐坊", aliases="海馬207", category="bar", city="新北市",
               address="新北市板橋區文化路一段20巷3弄"),
        lh_row("LH-003", name="體育館", category="arena", city="臺北市", address="臺北市松山區南京東路四段2號"),
    ]  # fmt: skip
    venues = by_id(run_build(tmp_path, rows, points={"LH-002": (25.0143, 121.4627)}))
    assert venues["LH-001"]["hints"] == [
        "Live house，臺北市萬華區",
        "L○○○○○ ○○○○ ○ ○○○○",
        "臺北市萬華區武昌街二段77號",
    ]
    assert venues["LH-002"]["hints"] == [
        "有固定演出的酒吧或咖啡廳，新北市板橋區",
        "海○○○○ ○○○○○○",
        "新北市板橋區文化路一段20巷3弄",  # no 號: the whole address
    ]
    assert venues["LH-003"]["hints"][0] == "體育館、巨蛋或展覽館，臺北市松山區"


def test_hint_one_uses_the_label_city_and_district() -> None:
    assert make_hints("某場", "Live house", "臺中市", "西屯區", "臺中市西屯區市政路1號")[0] == "Live house，臺中市西屯區"
    # No district found: the city only.
    assert make_hints("某場", "Live house", "臺中市", "", "臺中某處")[0] == "Live house，臺中市"


@pytest.mark.parametrize(
    ("name", "expected"),
    [("浮現", "浮○"), ("A", "A"), ("Looptopia", "L○○○○○○○○"), ("The Wall 公館", "T○○ ○○○○ ○○")],
)
def test_second_hint_keeps_the_first_character_and_the_spaces(name: str, expected: str) -> None:
    assert make_hints(name, "Live house", "臺北市", "中正區", "臺北市中正區1號")[1] == expected


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("臺北市中正區八德路一段1號", "中正區"),
        ("新北市三重區重新路1號", "三重區"),
        ("臺南市新市區中山路1號", "新市區"),
        ("臺北市大安區市民大道1號", "大安區"),
        ("新竹市東區光復路1號", "東區"),
        ("臺中市中區民族路1號", "中區"),
        ("臺東縣臺東市中華路1號", "臺東市"),
        ("彰化縣田中鎮中州路1號", "田中鎮"),
        ("屏東縣三地門鄉中正路1號", "三地門鄉"),
        ("台北市中正區八德路一段1號", "中正區"),  # 台 and 臺 are one spelling
        ("苗栗縣竹南鎮", "竹南鎮"),
        ("臺北市八德路一段1號", ""),  # nothing after the city looks like a district
        ("臺南市新市路1號", ""),  # 新市 here is a road, not a district
        ("臺北市中山街2號", ""),
        ("臺北市忠孝東道3號", ""),
        ("臺北市大安段4號", ""),
        ("臺北市長安巷5號", ""),
        ("", ""),
        ("八德路一段1號", ""),  # the city is missing
    ],
)
def test_district_is_the_first_town_after_the_city(address: str, expected: str) -> None:
    city = address[:3] if address[:3].endswith(("市", "縣")) else "臺北市"
    assert find_district(address, city) == expected


def test_category_labels_are_the_agreed_chinese_names(tmp_path: Path) -> None:
    assert CATEGORY_LABELS == {
        "livehouse": "Live house",
        "large_venue": "大型演出場館",
        "arena": "體育館、巨蛋或展覽館",
        "bar": "有固定演出的酒吧或咖啡廳",
    }
    rows = [lh_row(f"LH-{n:03d}", name=f"第{n}場", category=cat) for n, cat in enumerate(CATEGORY_LABELS, start=1)]
    for venue in run_build(tmp_path, rows):
        assert venue["category_label"] == CATEGORY_LABELS[str(venue["category"])]
        assert str(venue["hints"][0]).startswith(f"{venue['category_label']}，臺北市中正區")


# --- answers -----------------------------------------------------------------------------


def test_answers_are_name_aliases_brand_plus_branch_then_brand_all_normalized(tmp_path: Path) -> None:
    rows = [
        lh_row("LH-001", name="Left Bank", aliases="left  bank|河岸 留言|台北場", brand="Left", branch="Bank 2"),
        lh_row("LH-002", name="乙場", brand="Solo", branch="Taipei"),
    ]
    venues = by_id(run_build(tmp_path, rows))
    # Each brand has one row, so the bare brand is an answer too, after brand + branch.
    assert venues["LH-001"]["answers"] == ["leftbank", "河岸留言", "臺北場", "leftbank2", "left"]
    assert venues["LH-002"]["answers"] == ["乙場", "solotaipei", "solo"]


def test_a_row_without_a_brand_gets_no_brand_answer(tmp_path: Path) -> None:
    (venue,) = run_build(tmp_path, [lh_row(name="Alpha", aliases="Beta")])
    assert venue["answers"] == ["alpha", "beta"]


def test_brand_plus_branch_counts_and_the_bare_brand_does_not_when_there_are_several_branches(tmp_path: Path) -> None:
    venues = by_id(run_build(tmp_path, legacy_rows()))
    assert venues["LH-003"]["answers"][:2] == ["泰拉廳", "legacytera"]
    assert venues["LH-001"]["answers"][:1] == ["legacytaipei"]
    assert venues["LH-002"]["answers"][:2] == ["legacymax", "信義劇場legacymax"]
    assert all("legacy" not in v["answers"] for v in venues.values())


def test_brand_with_a_single_row_is_an_answer(tmp_path: Path) -> None:
    (venue,) = run_build(tmp_path, [lh_row(name="海邊的卡夫卡", brand="Kafka", branch="Taipei")])
    assert "kafka" in venue["answers"] and "kafkataipei" in venue["answers"]


def test_rows_with_keep_n_are_left_out_and_do_not_count_as_branches(tmp_path: Path) -> None:
    rows = [
        lh_row("LH-001", name="甲場", brand="Chain", branch="A"),
        lh_row("LH-002", name="乙場", brand="Chain", branch="B", keep="N"),
        lh_row("LH-003", name="丙場", keep="N"),
    ]
    inputs = make_inputs(tmp_path, rows)
    result = build_with_report(**inputs)
    assert [v["id"] for v in result.venues] == ["LH-001"]
    # Only one kept branch: the bare brand is an answer and the brand is not a multi-branch brand.
    assert result.venues[0]["answers"] == ["甲場", "chaina", "chain"]
    assert result.brands == {}


def test_bare_brand_used_as_an_alias_of_a_multi_branch_brand_fails(tmp_path: Path) -> None:
    rows = legacy_rows()
    rows[1] = lh_row("LH-002", name="Legacy MAX", aliases="Legacy", brand="Legacy", branch="MAX")
    problems = failure(tmp_path, rows)
    assert len(problems) == 1
    assert "LH-002" in problems[0] and "Legacy" in problems[0] and "bare brand" in problems[0]


def test_bare_brand_used_by_a_row_of_another_brand_fails(tmp_path: Path) -> None:
    rows = [*legacy_rows(), lh_row("LH-004", name="Legacy")]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1 and "LH-004" in problems[0] and "bare brand" in problems[0]


def test_bare_brand_spelled_with_other_case_or_spaces_still_fails(tmp_path: Path) -> None:
    rows = [*legacy_rows(), lh_row("LH-004", name="乙場", aliases="LEGACY")]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1 and "LH-004" in problems[0]


def test_brands_hold_only_multi_branch_brands_with_the_shortest_example(tmp_path: Path) -> None:
    rows = [
        *legacy_rows(),
        lh_row("LH-004", name="獨家場", brand="Solo", branch="Taipei"),
        lh_row("LH-005", name="甲", brand="Pair", branch="Taipei"),
        lh_row("LH-006", name="乙", brand="PAIR", branch="B"),
    ]
    brands = build(**make_inputs(tmp_path, rows))["brands"]
    # The key is norm(brand); the value is the shortest brand + branch as written.
    assert brands == {"legacy": "LegacyMAX", "pair": "PAIRB"}


def test_brand_without_a_branch_fails(tmp_path: Path) -> None:
    problems = failure(tmp_path, [lh_row(name="甲場", brand="Chain")])
    assert len(problems) == 1 and "LH-001" in problems[0] and "branch" in problems[0]


# --- ambiguity ---------------------------------------------------------------------------


def test_alias_equal_to_another_rows_name_fails_and_names_the_row_with_the_alias(tmp_path: Path) -> None:
    rows = [lh_row("LH-001", name="甲場"), lh_row("LH-002", name="乙場", aliases="甲 場")]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1
    assert problems[0].startswith("LH-002") and "LH-001" in problems[0] and "甲 場" in problems[0]


def test_two_rows_with_the_same_name_fail(tmp_path: Path) -> None:
    rows = [lh_row("LH-001", name="Alpha Hall"), lh_row("LH-002", name="ALPHA hall")]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1 and problems[0].startswith("LH-002") and "LH-001" in problems[0]


def test_brand_plus_branch_equal_to_another_rows_name_fails(tmp_path: Path) -> None:
    rows = [lh_row("LH-001", name="LegacyTera"), lh_row("LH-002", name="乙場", brand="Legacy", branch="Tera")]
    rows.append(lh_row("LH-003", name="丙場", brand="Legacy", branch="Max"))
    problems = failure(tmp_path, rows)
    assert len(problems) == 1 and problems[0].startswith("LH-002") and "LH-001" in problems[0]


def test_aliases_shared_by_rows_are_removed_from_all_and_reported(tmp_path: Path) -> None:
    rows = [
        lh_row("LH-001", name="甲場", aliases="共用|Alpha"),
        lh_row("LH-002", name="乙場", aliases="共 用|Beta"),
    ]
    result = build_with_report(**make_inputs(tmp_path, rows))
    assert result.ambiguous == {"共用": ["LH-001", "LH-002"]}
    venues = by_id(result.venues)
    assert venues["LH-001"]["answers"] == ["甲場", "alpha"]
    assert venues["LH-002"]["answers"] == ["乙場", "beta"]


def test_no_ambiguity_gives_an_empty_report(tmp_path: Path) -> None:
    rows = [lh_row("LH-001", name="甲場"), lh_row("LH-002", name="乙場")]
    assert build_with_report(**make_inputs(tmp_path, rows)).ambiguous == {}


def test_row_left_without_answers_fails(tmp_path: Path) -> None:
    # The name normalizes to nothing (a lone combining accent), and the only alias is shared.
    rows = [lh_row("LH-001", name="́", aliases="共用"), lh_row("LH-002", name="乙場", aliases="共用")]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1 and "LH-001" in problems[0] and "no answer left" in problems[0]


def test_row_without_typeable_answer_fails(tmp_path: Path) -> None:
    # A Latin phrase followed by a Chinese word is two guesses, so the name cannot be typed as one answer.
    rows = [lh_row("LH-001", name="Alpha 測試場"), lh_row("LH-002", name="乙場")]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1
    assert "LH-001" in problems[0] and "typed" in problems[0] and "LH-002" not in problems[0]


def test_one_typeable_answer_is_enough(tmp_path: Path) -> None:
    (venue,) = run_build(tmp_path, [lh_row(name="Alpha 測試場", aliases="Alpha")])
    assert venue["answers"][:2] == ["alpha測試場", "alpha"]


def test_brand_plus_branch_can_be_the_typeable_answer(tmp_path: Path) -> None:
    (venue,) = run_build(tmp_path, [lh_row(name="Alpha 測試場", brand="Legacy", branch="台中")])
    assert venue["answers"][:3] == ["alpha測試場", "legacy臺中", "legacy"]


def test_an_ambiguous_answer_does_not_count_as_typeable(tmp_path: Path) -> None:
    rows = [
        lh_row("LH-001", name="Alpha 測試場", aliases="Shared"),
        lh_row("LH-002", name="乙場", aliases="Shared"),
    ]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1 and "LH-001" in problems[0] and "typed" in problems[0]


# --- hint3 notes ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("苗栗縣頭份市（門牌未查到）", "苗栗縣頭份市"),
        ("苗栗縣頭份市 (門牌未查到)", "苗栗縣頭份市"),
        ("臺北市中正區八德路一段（舊址）1號", "臺北市中正區八德路一段1號"),
        ("臺北市中正區八德路一段1號（B1）", "臺北市中正區八德路一段1號"),
    ],
)
def test_hint3_drops_bracketed_notes(address: str, expected: str) -> None:
    assert make_hints("某場", "Live house", "臺北市", "中正區", address)[2] == expected


def test_bracketed_note_is_not_shown_but_the_address_field_is_kept(tmp_path: Path) -> None:
    (venue,) = run_build(tmp_path, [lh_row(name="甲場", address="臺北市中正區（門牌未查到）")])
    assert venue["hints"][2] == "臺北市中正區"
    assert venue["address"] == "臺北市中正區（門牌未查到）"


# --- hint3 leak --------------------------------------------------------------------------


def test_hint3_containing_an_answer_fails_and_lists_the_id(tmp_path: Path) -> None:
    rows = [
        lh_row("LH-001", name="八德路"),  # the answer is part of the address
        lh_row("LH-002", name="乙場"),
    ]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1 and "LH-001" in problems[0] and "hint3" in problems[0]


def test_hint3_leak_is_compared_after_normalization(tmp_path: Path) -> None:
    rows = [lh_row("LH-001", name="Main Rd", address="臺北市中正區main  rd 1號", aliases="乙場")]
    problems = failure(tmp_path, rows)
    assert len(problems) == 1 and "LH-001" in problems[0]


def test_short_answers_inside_hint3_are_allowed(tmp_path: Path) -> None:
    # "八德" has two characters, below the limit of three.
    (venue,) = run_build(tmp_path, [lh_row(name="八德")])
    assert venue["answers"] == ["八德"]


def test_hint3_stops_at_the_first_hao_so_a_later_answer_is_not_a_leak(tmp_path: Path) -> None:
    rows = [lh_row(name="華山館", address="臺北市中正區八德路一段1號 華山館")]
    (venue,) = run_build(tmp_path, rows)
    assert venue["hints"][2] == "臺北市中正區八德路一段1號"


# --- derived answers --------------------------------------------------------------------


def test_short_names_are_derived_after_the_explicit_answers(tmp_path: Path) -> None:
    rows = [
        lh_row("LH-001", name="Revolver 左輪手槍", aliases="Revolver"),
        lh_row("LH-002", name="臺北大巨蛋", category="arena", address="臺北市信義區忠孝東路四段515號"),
    ]
    venues = by_id(run_build(tmp_path, rows))
    # "Revolver 左輪手槍" cannot be typed in Discord as one answer, so the alias carries the row; 左輪手槍 is derived.
    assert venues["LH-001"]["answers"] == ["revolver左輪手槍", "revolver", "左輪手槍"]
    assert venues["LH-002"]["answers"] == ["臺北大巨蛋", "大巨蛋"]


def test_livehouse_words_are_stripped_from_names_and_aliases(tmp_path: Path) -> None:
    rows = [lh_row("LH-001", name="迴響音樂展演空間", aliases="Echo Live House")]
    (venue,) = run_build(tmp_path, rows)
    assert venue["answers"][:2] == ["迴響音樂展演空間", "echolivehouse"]
    assert {"迴響", "echo"} <= set(venue["answers"][2:])


def test_derived_name_equal_to_another_rows_explicit_answer_is_dropped(tmp_path: Path) -> None:
    rows = [lh_row("LH-001", name="花聲音樂酒吧"), lh_row("LH-002", name="乙場", aliases="花聲")]
    result = build_with_report(**make_inputs(tmp_path, rows))
    venues = by_id(result.venues)
    assert "花聲" not in venues["LH-001"]["answers"] and "花聲" in venues["LH-002"]["answers"]
    assert result.derived_dropped == {"花聲": ["LH-001"]}
    assert result.ambiguous == {}


def test_derived_name_made_by_two_rows_is_dropped_from_both(tmp_path: Path) -> None:
    rows = [lh_row("LH-001", name="花聲音樂酒吧"), lh_row("LH-002", name="花聲咖啡館")]
    result = build_with_report(**make_inputs(tmp_path, rows))
    venues = by_id(result.venues)
    assert "花聲" not in venues["LH-001"]["answers"] + venues["LH-002"]["answers"]
    assert result.derived_dropped["花聲"] == ["LH-001", "LH-002"]


def test_the_bare_brand_of_a_chain_with_several_branches_is_not_derived(tmp_path: Path) -> None:
    rows = [
        lh_row("LH-001", name="Legacy Bar", brand="Legacy", branch="A"),  # stripping "Bar" would leave the brand
        lh_row("LH-002", name="乙場", brand="Legacy", branch="B"),
    ]
    result = build_with_report(**make_inputs(tmp_path, rows))
    assert all("legacy" not in v["answers"] for v in result.venues)
    assert "legacy" not in result.derived_dropped  # blocked up front, not a collision


def test_a_derived_name_that_would_give_away_hint3_is_not_added(tmp_path: Path) -> None:
    # The address has Alpha, so deriving it from "Alpha Live House" would put it in hint3.
    rows = [lh_row("LH-001", name="Alpha Live House", address="臺北市中正區Alpha路1號")]
    (venue,) = run_build(tmp_path, rows)
    assert venue["answers"] == ["alphalivehouse"]


def test_no_explicit_answer_is_ever_removed_by_derivation(tmp_path: Path) -> None:
    rows = [lh_row("LH-001", name="花聲音樂酒吧", aliases="花聲"), lh_row("LH-002", name="花聲咖啡館")]
    venues = by_id(run_build(tmp_path, rows))
    assert venues["LH-001"]["answers"][:2] == ["花聲音樂酒吧", "花聲"]
    assert venues["LH-002"]["answers"][:1] == ["花聲咖啡館"]
    assert "花聲" not in venues["LH-002"]["answers"]


# --- coordinates -------------------------------------------------------------------------


def test_coordinate_outside_city_fails(tmp_path: Path) -> None:
    problems = failure(tmp_path, [lh_row()], points={"LH-001": TAITUNG})
    assert len(problems) == 1 and "LH-001" in problems[0] and "not inside 臺北市" in problems[0]


def test_coordinate_is_checked_against_the_rows_own_city(tmp_path: Path) -> None:
    rows = [
        lh_row("LH-001", city="臺中市", address="臺中市西屯區市政路1號"),
        lh_row("LH-002", name="乙場", city="臺中市", address="臺中市西屯區市政路2號"),
    ]
    problems = failure(tmp_path, rows, points={"LH-001": TAICHUNG, "LH-002": TAIPEI})
    assert len(problems) == 1 and "LH-002" in problems[0] and "not inside 臺中市" in problems[0]


def test_missing_coordinate_fails(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [lh_row()])
    inputs["coords_json"].write_text("{}", encoding="utf-8")
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    assert len(excinfo.value.problems) == 1
    assert "LH-001" in excinfo.value.problems[0] and "coordinates" in excinfo.value.problems[0]


@pytest.mark.parametrize("coord", [{"lat": 25.0}, {"lat": "25.0", "lon": "121.5"}, {"lat": None, "lon": 121.5}, [25, 121]])
def test_unusable_coordinate_fails(tmp_path: Path, coord: object) -> None:
    problems = failure(tmp_path, [lh_row()], extra_coords={"LH-001": coord})
    assert len(problems) == 1 and "coordinates" in problems[0]


@pytest.mark.parametrize("precision", ["exact", "", None, 3])
def test_bad_precision_fails(tmp_path: Path, precision: object) -> None:
    coord = {"lat": TAIPEI[0], "lon": TAIPEI[1], "precision": precision, "source": "x"}
    problems = failure(tmp_path, [lh_row()], extra_coords={"LH-001": coord})
    assert len(problems) == 1 and "LH-001" in problems[0] and "precision" in problems[0]


@pytest.mark.parametrize("precision", ["venue", "area", "city"])
def test_the_three_precisions_are_accepted(tmp_path: Path, precision: str) -> None:
    coord = {"lat": 25.0713763, "lon": 121.5218319, "precision": precision, "source": "x"}
    inputs = make_inputs(tmp_path, [lh_row()], extra_coords={"LH-001": coord})
    (venue,) = build(**inputs)["venues"]
    assert (venue["lat"], venue["lon"]) == (25.0713763, 121.5218319)


def test_coordinate_id_missing_from_the_list_fails_and_names_it(tmp_path: Path) -> None:
    coord = {"lat": TAIPEI[0], "lon": TAIPEI[1], "precision": "venue", "source": "x"}
    problems = failure(tmp_path, [lh_row()], extra_coords={"LH-999": coord})
    assert len(problems) == 1 and "LH-999" in problems[0] and "livehouses.csv" in problems[0]


def test_coordinates_of_a_keep_n_row_are_allowed_and_not_required(tmp_path: Path) -> None:
    rows = [lh_row("LH-001"), lh_row("LH-002", name="乙場", keep="N"), lh_row("LH-003", name="丙場", keep="N")]
    inputs = make_inputs(tmp_path, rows)
    coords = json.loads(inputs["coords_json"].read_text(encoding="utf-8"))
    del coords["LH-003"]
    inputs["coords_json"].write_text(json.dumps(coords), encoding="utf-8")
    assert [v["id"] for v in build(**inputs)["venues"]] == ["LH-001"]


# --- inputs and output shape -------------------------------------------------------------


def test_output_is_sorted_by_id_and_has_the_agreed_fields(tmp_path: Path) -> None:
    rows = [lh_row("LH-B-002", name="乙場"), lh_row("LH-A-009", name="甲場", category="bar")]
    venues = run_build(tmp_path, rows)
    assert [v["id"] for v in venues] == ["LH-A-009", "LH-B-002"]
    assert list(venues[0]) == [
        "id", "name", "brand", "branch", "category", "category_label", "city", "district",
        "address", "lat", "lon", "answers", "hints",
    ]  # fmt: skip
    assert venues[0] == {
        "id": "LH-A-009", "name": "甲場", "brand": "", "branch": "", "category": "bar",
        "category_label": "有固定演出的酒吧或咖啡廳", "city": "臺北市", "district": "中正區",
        "address": "臺北市中正區八德路一段1號", "lat": TAIPEI[0], "lon": TAIPEI[1], "answers": ["甲場"],
        "hints": ["有固定演出的酒吧或咖啡廳，臺北市中正區", "甲○", "臺北市中正區八德路一段1號"],
    }  # fmt: skip


def test_brand_and_branch_are_copied_to_the_record(tmp_path: Path) -> None:
    venues = by_id(run_build(tmp_path, legacy_rows()))
    assert (venues["LH-002"]["brand"], venues["LH-002"]["branch"]) == ("Legacy", "MAX")


def test_a_missing_district_is_an_empty_string(tmp_path: Path) -> None:
    (venue,) = run_build(tmp_path, [lh_row(address="臺北市某處")])
    assert venue["district"] == "" and venue["hints"][0] == "Live house，臺北市"


@pytest.mark.parametrize(
    ("override", "word"),
    [
        ({"category": "club"}, "category"),
        ({"category": ""}, "category"),
        ({"keep": "maybe"}, "keep"),
        ({"city": "火星市"}, "city"),
        ({"name": ""}, "name"),
    ],
)
def test_invalid_field_fails_and_names_the_row(tmp_path: Path, override: dict[str, str], word: str) -> None:
    problems = failure(tmp_path, [lh_row(**override)])
    assert any("LH-001" in p and word in p for p in problems)


def test_duplicate_id_fails(tmp_path: Path) -> None:
    problems = failure(tmp_path, [lh_row("LH-001"), lh_row("LH-001", name="乙場")])
    assert len(problems) == 1 and "LH-001" in problems[0] and "more than once" in problems[0]


def test_missing_column_fails(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [lh_row()])
    columns = [c for c in LIVEHOUSE_COLUMNS if c != "address"]
    with inputs["livehouses_csv"].open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore", lineterminator="\r\n")
        writer.writeheader()
        writer.writerow(lh_row())
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    assert "address" in excinfo.value.problems[0]


def test_blank_rows_from_a_spreadsheet_are_skipped(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [lh_row()])
    with inputs["livehouses_csv"].open("a", encoding="utf-8", newline="") as handle:
        handle.write("," * (len(LIVEHOUSE_COLUMNS) - 1) + "\r\n")
    assert len(build(**inputs)["venues"]) == 1


def test_every_problem_is_listed_before_the_build_stops(tmp_path: Path) -> None:
    rows = [
        lh_row("LH-001", name="Alpha 測試場"),  # nothing typeable
        lh_row("LH-002", name="乙場"),  # point outside the city
        lh_row("LH-003", name="丙場", category="club"),  # unknown category
        lh_row("LH-004", name="八德路"),  # hint3 leak
    ]
    coord = {"lat": TAIPEI[0], "lon": TAIPEI[1], "precision": "venue", "source": "x"}
    problems = failure(tmp_path, rows, points={"LH-002": TAITUNG}, extra_coords={"LH-999": coord})
    assert len(problems) == 5
    for lid in ("LH-001", "LH-002", "LH-003", "LH-004", "LH-999"):
        assert sum(lid in p for p in problems) == 1


def test_a_missing_csv_raises(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [lh_row()])
    inputs["livehouses_csv"].unlink()
    with pytest.raises(FileNotFoundError):
        build(**inputs)


def test_a_missing_coords_file_is_a_build_error_naming_the_file(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [lh_row("LH-001"), lh_row("LH-001", name="乙場")])
    inputs["coords_json"].unlink()
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    assert any(p.startswith("livehouse_coords.json") and "not found" in p for p in excinfo.value.problems)
    assert any("more than once" in p for p in excinfo.value.problems)


def test_csv_not_saved_as_utf8_fails_and_names_the_file(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [lh_row()])
    path = inputs["livehouses_csv"]
    path.write_bytes(path.read_text(encoding="utf-8-sig").encode("cp950"))
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    (problem,) = excinfo.value.problems
    assert problem.startswith("livehouses.csv") and "UTF-8" in problem


def test_coords_with_a_json_syntax_error_fail_and_name_the_file(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, [lh_row()])
    inputs["coords_json"].write_text("{", encoding="utf-8")
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    (problem,) = excinfo.value.problems
    assert problem.startswith("livehouse_coords.json") and "JSON" in problem


@pytest.mark.parametrize("text", ["[]", '"LH-001"', "null"])
def test_coords_that_are_not_an_object_fail(tmp_path: Path, text: str) -> None:
    inputs = make_inputs(tmp_path, [lh_row()])
    inputs["coords_json"].write_text(text, encoding="utf-8")
    with pytest.raises(BuildError) as excinfo:
        build(**inputs)
    (problem,) = excinfo.value.problems
    assert problem.startswith("livehouse_coords.json") and "object" in problem


# --- command line ------------------------------------------------------------------------


def cli_args(inputs: dict[str, Path], out: Path) -> list[str]:
    return [
        "--livehouses", str(inputs["livehouses_csv"]),
        "--coords", str(inputs["coords_json"]),
        "--counties", str(inputs["counties_json"]),
        "--out", str(out),
    ]  # fmt: skip


def test_cli_writes_the_file_and_prints_the_ambiguity_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [*legacy_rows(), lh_row("LH-004", name="乙場", aliases="共用"), lh_row("LH-005", name="丙場", aliases="共用")]
    inputs = make_inputs(tmp_path, rows)
    out = tmp_path / "games" / "livehouses" / "livehouses.json"
    assert main(cli_args(inputs, out)) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "共用" in captured.out and "LH-004" in captured.out and "LH-005" in captured.out
    assert "5 venues" in captured.out and "1 brand" in captured.out
    result = build_with_report(**inputs)
    assert f"derived {result.derived} short answer(s); dropped {len(result.derived_dropped)}" in captured.out
    written = out.read_text(encoding="utf-8")
    assert written.endswith("\n") and "泰拉廳" in written  # ensure_ascii=False
    data = json.loads(written)
    assert list(data) == ["venues", "brands"]
    assert data == build(**inputs)


def test_cli_prints_every_problem_and_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rows = [lh_row("LH-001", name="Alpha 測試場"), lh_row("LH-002", name="乙場")]
    inputs = make_inputs(tmp_path, rows, points={"LH-002": TAITUNG})
    out = tmp_path / "livehouses.json"
    assert main(cli_args(inputs, out)) == 1
    err = capsys.readouterr().err
    assert "LH-001" in err and "LH-002" in err
    assert not out.exists()


def test_cli_reports_a_missing_coords_file_as_a_failed_build_naming_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inputs = make_inputs(tmp_path, [lh_row()])
    inputs["coords_json"].unlink()
    out = tmp_path / "livehouses.json"
    assert main(cli_args(inputs, out)) == 1
    err = capsys.readouterr().err
    assert "build failed" in err and "livehouse_coords.json" in err
    assert not out.exists()


def test_cli_reports_a_missing_csv(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    inputs = make_inputs(tmp_path, [lh_row()])
    inputs["livehouses_csv"].unlink()
    assert main(cli_args(inputs, tmp_path / "livehouses.json")) == 1
    assert "livehouses.csv" in capsys.readouterr().err


def test_cli_does_not_report_a_bug_in_the_build_as_an_input_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(**_: Path) -> None:
        raise ValueError("a bug, not an input problem")

    monkeypatch.setattr("tools.build_livehouses.build_with_report", broken)
    inputs = make_inputs(tmp_path, [lh_row()])
    with pytest.raises(ValueError, match="a bug"):
        main(cli_args(inputs, tmp_path / "livehouses.json"))


def test_script_runs_directly_from_another_directory(tmp_path: Path) -> None:
    inputs = make_inputs(tmp_path, legacy_rows())
    out = tmp_path / "out" / "livehouses.json"
    done = subprocess.run(
        [sys.executable, str(SCRIPT), *cli_args(inputs, out)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        check=False,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert json.loads(out.read_text(encoding="utf-8")) == build(**inputs)


def test_checked_in_file_matches_a_fresh_build() -> None:
    on_disk = json.loads((ROOT / "games/livehouses/livehouses.json").read_text(encoding="utf-8"))
    assert build() == on_disk, (
        "games/livehouses/livehouses.json is out of date: run .venv/bin/python tools/build_livehouses.py"
    )
