import pytest

from textnorm import norm
from tools.aliases import FESTIVAL_RULES, LIVEHOUSE_RULES, DeriveRules, derive_aliases, derive_keys, script_parts

# --- script parts ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("這牆 The Wall", ["這牆", "The Wall"]),
        ("Revolver 左輪手槍", ["Revolver", "左輪手槍"]),
        ("河岸 留言 西門紅樓", ["河岸 留言 西門紅樓"]),
        ("The Wall Live House 這牆", ["The Wall Live House", "這牆"]),
        # A word that mixes scripts stays whole and separates its neighbours.
        ("Legacy台中 Taichung 傳", ["Legacy台中", "Taichung", "傳"]),
        ("Alpha 測試場 Beta", ["Alpha", "測試場", "Beta"]),
        ("單一", ["單一"]),
        ("", []),
    ],
)
def test_script_parts(text: str, expected: list[str]) -> None:
    assert script_parts(text) == expected


# --- suffixes, prefixes and endings ------------------------------------------------------


def keys(text: str, rules: DeriveRules = LIVEHOUSE_RULES) -> list[str]:
    return derive_keys([text], rules)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("迴響音樂展演空間", "迴響"),
        ("福大祿昌文藝展演空間", "福大祿昌文藝"),
        ("傳音樂藝文展演空間", "傳"),  # one character: too short, so it is not offered
        ("某某展演館", "某某"),
        ("某某音樂餐廳", "某某"),
        ("某某餐酒館", "某某"),
        ("某某咖啡館", "某某"),
        ("某某爵士酒吧", "某某"),
        ("某某酒吧", "某某"),
        ("藝耕 Live House", "藝耕"),
        ("Alpha LiveHouse", "alpha"),
        ("Alpha live space", "alpha"),
        ("Cool Music Bar", "cool"),
        ("Cool Café", "cool"),
        ("Cool Lounge", "cool"),
        ("Cool Restaurant", "cool"),
    ],
)
def test_livehouse_suffixes_are_stripped(text: str, expected: str) -> None:
    if len(expected) < 2:
        assert expected not in keys(text)
    else:
        assert expected in keys(text)
    assert norm(text) in keys(text)  # the original is kept


def test_english_suffix_after_a_chinese_word_is_stripped() -> None:
    assert "藝耕" in keys("藝耕Live House")


def test_english_suffix_must_be_a_whole_word() -> None:
    assert "crow" not in keys("Crowbar")
    assert "crowbar" in keys("Crowbar")
    assert "crow" in keys("Crow Bar")


def test_suffixes_are_stripped_repeatedly() -> None:
    # Taipei prefix first, then 音樂餐廳, and the English words one after another.
    assert "海邊" in keys("臺北海邊音樂餐廳")
    assert "cool" in keys("Cool Cafe Bar")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("濱海搖滾音樂祭", "濱海"),
        ("新月沙灣海洋音樂祭", "新月沙灣"),
        ("某某海洋音樂季", "某某"),
        ("某某國際音樂節", "某某"),
        ("某某音樂藝術節", "某某"),
        ("某某音樂嘉年華", "某某"),
        ("某某祭", "某某"),
        ("某某季", "某某"),
        ("Foo Music Festival", "foo"),
        ("Foo Festival", "foo"),
        ("Foo Fest", "foo"),
    ],
)
def test_festival_suffixes_are_stripped(text: str, expected: str) -> None:
    assert expected in keys(text, FESTIVAL_RULES)


def test_livehouse_rules_do_not_strip_festival_suffixes() -> None:
    assert "濱海" not in keys("濱海搖滾音樂祭")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("臺北大巨蛋", "大巨蛋"),
        ("台北大巨蛋", "大巨蛋"),
        ("新北市藝文空間甲", "藝文空間甲"),
        ("高雄流行音樂中心", "流行音樂中心"),
        ("嘉義市搖滾", "搖滾"),
        ("花蓮 Alpha", "alpha"),
    ],
)
def test_leading_place_name_is_stripped(text: str, expected: str) -> None:
    # 搖滾 is a stop word, so only the others must show up.
    if expected == "搖滾":
        assert expected not in keys(text)
    else:
        assert expected in keys(text)


def test_place_prefix_takes_the_city_marker_with_it() -> None:
    assert "樂樂" in keys("嘉義市樂樂")
    assert "樂樂" in keys("嘉義縣樂樂")
    assert "市樂樂" not in keys("嘉義市樂樂")


def test_festival_ending_swap() -> None:
    result = keys("河海音樂季", FESTIVAL_RULES)
    assert {"河海音樂祭", "河海音樂節", "河海"} <= set(result)
    assert "河海音樂祭" not in keys("河海音樂季")  # festivals only


def test_real_names() -> None:
    assert "revolver" in keys("Revolver 左輪手槍") and "左輪手槍" in keys("Revolver 左輪手槍")
    assert {"這牆", "thewall"} <= set(keys("這牆 The Wall"))


# --- the filter --------------------------------------------------------------------------


def test_minimum_length_is_two_with_chinese_and_three_without() -> None:
    assert "傳" not in keys("傳音樂展演空間")
    assert "ab" not in keys("Ab Bar")
    assert "abc" in keys("Abc Bar")
    assert "左輪" in keys("左輪 音樂酒吧")
    assert "a1" not in keys("A1 Bar")


@pytest.mark.parametrize("text", ["Live House", "Music Bar", "音樂酒吧", "The Cafe", "Jazz Club", "爵士酒吧", "咖啡館"])
def test_generic_words_are_never_offered(text: str) -> None:
    assert not {"live", "music", "bar", "cafe", "the", "jazz", "club", "音樂", "酒吧", "咖啡", "爵士"} & set(keys(text))


def test_stoplist_covers_the_festival_words_too() -> None:
    assert not {"音樂", "音樂祭", "音樂節", "搖滾", "海洋", "國際", "festival", "fest"} & set(keys("搖滾音樂祭", FESTIVAL_RULES))
    assert not {"海洋", "國際", "音樂祭"} & set(keys("海洋音樂祭", FESTIVAL_RULES))
    assert not {"festival", "fest"} & set(keys("Music Festival Fest", FESTIVAL_RULES))


def test_a_bare_place_name_is_not_offered() -> None:
    assert "臺北" not in keys("臺北音樂祭", FESTIVAL_RULES)
    assert "高雄" not in keys("高雄咖啡館")


def test_keys_are_normalized_without_duplicates_and_in_a_fixed_order() -> None:
    first = derive_keys(["台北 Foo Bar", "foo bar"], LIVEHOUSE_RULES)
    assert first == derive_keys(["台北 Foo Bar", "foo bar"], LIVEHOUSE_RULES)
    assert len(first) == len(set(first))
    assert all(key == norm(key) for key in first)
    assert first[0] == "臺北foobar" and "foobar" in first


# --- collisions --------------------------------------------------------------------------


def derive(
    sources: dict[str, list[str]],
    explicit: dict[str, list[str]] | None = None,
    **kwargs: object,
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    result = derive_aliases(
        sources,
        explicit if explicit is not None else {rid: [norm(t) for t in texts] for rid, texts in sources.items()},
        FESTIVAL_RULES,
        **kwargs,  # type: ignore[arg-type]
    )
    return result.keys, result.dropped


def test_a_derived_key_that_is_an_explicit_answer_of_another_row_is_dropped() -> None:
    sources = {"A": ["濱海搖滾音樂祭"], "B": ["濱海", "乙音樂祭"]}
    kept, dropped = derive(sources)
    assert "濱海" not in kept["A"]
    assert dropped == {"濱海": ["A"]}
    # The explicit answer of B is untouched: derive_aliases only ever returns additions.
    assert "濱海" not in kept["B"]


def test_a_derived_key_that_is_an_explicit_answer_of_the_same_row_is_not_a_new_answer() -> None:
    kept, dropped = derive({"A": ["濱海搖滾音樂祭", "濱海"]})
    assert "濱海" not in kept["A"] and dropped == {}


def test_a_key_derived_by_two_rows_is_dropped_from_both() -> None:
    sources = {"A": ["濱海搖滾音樂祭"], "B": ["濱海海洋音樂祭"], "C": ["獨特音樂祭"]}
    kept, dropped = derive(sources)
    assert "濱海" not in kept["A"] and "濱海" not in kept["B"]
    assert dropped["濱海"] == ["A", "B"]
    assert "獨特" in kept["C"]


def test_an_explicit_answer_removed_as_ambiguous_is_not_given_back_by_derivation() -> None:
    # "濱海" is an explicit answer of A and B (the build removed it from both); A derives it again.
    explicit = {"A": ["濱海搖滾音樂祭", "濱海"], "B": ["乙音樂祭", "濱海"]}
    kept, dropped = derive({"A": ["濱海搖滾音樂祭"], "B": ["乙音樂祭"]}, explicit)
    assert "濱海" not in kept["A"]
    assert dropped == {"濱海": ["A"]}


def test_blocked_keys_and_skipped_keys_are_never_offered() -> None:
    sources = {"A": ["Legacy Taipei Bar"]}
    kept, dropped = derive(sources, blocked=["legacytaipei"])
    assert "legacytaipei" not in kept["A"]
    kept, dropped = derive(sources, skip=lambda rid, key: key == "legacytaipei")
    assert "legacytaipei" not in kept["A"]
    assert dropped == {}  # a blocked or skipped key is not a collision


def test_added_counts_the_kept_keys() -> None:
    result = derive_aliases({"A": ["濱海搖滾音樂祭"]}, {"A": ["濱海搖滾音樂祭"]}, FESTIVAL_RULES)
    assert result.added == len(result.keys["A"]) > 0
