import json
from collections import Counter
from pathlib import Path

import pytest

from tools.build_universities import (
    OUT_JSON,
    build,
    build_alias_map,
    categorize,
    derived_aliases,
    norm,
)

SCHOOLS = json.loads(Path(OUT_JSON).read_text(encoding="utf-8"))


def owner_of(alias: str) -> list[str]:
    return [s["name"] for s in SCHOOLS if norm(alias) in s["aliases"]]


def test_counts_match_moe_114() -> None:
    # MOE 114 school year: 139 schools in total.
    assert len(SCHOOLS) == 139
    assert Counter(s["category"] for s in SCHOOLS) == {"university": 73, "tech": 54, "junior": 12}


def test_checked_in_file_matches_a_fresh_build() -> None:
    assert build() == SCHOOLS


def test_every_alias_belongs_to_one_school() -> None:
    seen = Counter(a for s in SCHOOLS for a in s["aliases"])
    assert [a for a, n in seen.items() if n > 1] == []


@pytest.mark.parametrize(
    ("alias", "school"),
    [
        ("台大", "國立臺灣大學"),
        ("臺大", "國立臺灣大學"),
        ("師大", "國立臺灣師範大學"),
        ("交大", "國立陽明交通大學"),
        ("北科", "國立臺北科技大學"),
        ("台科大", "國立臺灣科技大學"),
        ("長庚", "長庚大學"),
        ("長庚科大", "長庚科技大學"),
        ("中華", "中華大學"),
        ("中華科大", "中華科技大學"),
        ("朝陽", "朝陽科技大學"),
        ("馬偕護專", "馬偕醫護管理專科學校"),
        ("馬偕醫", "馬偕醫學大學"),
        ("耕莘", "耕莘健康管理專科學校"),
        ("南台", "南臺科技大學"),
        ("淡江大學", "淡江大學"),
    ],
)
def test_common_names_resolve(alias: str, school: str) -> None:
    assert owner_of(alias) == [school]


def test_generic_names_do_not_unlock_anything() -> None:
    for alias in ("台北", "高雄", "大學", "國立"):
        assert owner_of(alias) == []


def test_categorize() -> None:
    assert categorize("朝陽科技大學") == ("tech", "朝陽")
    assert categorize("南亞技術學院") == ("tech", "南亞")
    assert categorize("聖母醫護管理專科學校") == ("junior", "聖母")
    assert categorize("法鼓文理學院") == ("university", "法鼓文理")


def test_derived_aliases_drop_prefix_and_suffix() -> None:
    assert {"國立清華大學", "清華大學", "清華"} <= derived_aliases("國立清華大學")


def test_ambiguous_derived_alias_is_dropped() -> None:
    result = build_alias_map(["甲乙大學", "甲乙科技大學"], {})
    assert "甲乙" not in result["甲乙大學"] + result["甲乙科技大學"]


def test_curated_alias_conflict_is_an_error() -> None:
    with pytest.raises(ValueError, match="two schools"):
        build_alias_map(["甲大學", "乙大學"], {"甲大學": ["同"], "乙大學": ["同"]})
