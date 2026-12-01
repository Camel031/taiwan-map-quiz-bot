import json
from pathlib import Path

from scores import LEGACY_GAME, Scoreboard, parse_guesses


def test_parse_single_guess() -> None:
    assert parse_guesses("板橋") == ["板橋"]


def test_parse_multiple_separators() -> None:
    assert parse_guesses(" 板橋 三重，新莊、蘆洲 ") == ["板橋", "三重", "新莊", "蘆洲"]


def test_parse_drops_duplicates_in_order() -> None:
    assert parse_guesses("北區 中區 北區") == ["北區", "中區"]


def test_parse_accepts_romanized_names() -> None:
    assert parse_guesses("Taipei") == ["Taipei"]
    assert parse_guesses("台北 Banqiao, 新竹") == ["台北", "Banqiao", "新竹"]


def test_parse_joins_multi_word_english_names() -> None:
    assert parse_guesses("Taipei Main Station") == ["Taipei Main Station"]
    assert parse_guesses("Taipei, Banqiao") == ["Taipei", "Banqiao"]
    assert parse_guesses("西門 Formosa Boulevard 左營") == ["西門", "Formosa Boulevard", "左營"]
    assert parse_guesses("Kaohsiung Int'l Airport") == ["Kaohsiung Int'l Airport"]


def test_parse_accepts_chinese_with_digits() -> None:
    assert parse_guesses("台北101") == ["台北101"]
    assert parse_guesses("台北101/世貿") == ["台北101", "世貿"]


def test_parse_ignores_messages_with_other_characters() -> None:
    assert parse_guesses("https://example.com") == []
    assert parse_guesses("!rank") == []
    assert parse_guesses("板橋 123") == []
    assert parse_guesses("板橋!") == []
    assert parse_guesses("板橋 :)") == []
    assert parse_guesses("101") == []
    assert parse_guesses("a") == []
    assert parse_guesses("Legacy台中!") == []
    assert parse_guesses("こんにちは") == []
    assert parse_guesses("3×4") == []


def test_parse_joins_numbers_to_english_words() -> None:
    assert parse_guesses("Super 346") == ["Super 346"]
    assert parse_guesses("TaiNEX 1") == ["TaiNEX 1"]
    assert parse_guesses("1709 Music Bar") == ["1709 Music Bar"]
    assert parse_guesses("S2O 101") == ["S2O 101"]
    assert parse_guesses("2026 WATERBOMB 高雄") == ["2026 WATERBOMB", "高雄"]


def test_parse_accepts_punctuation_used_in_names() -> None:
    assert parse_guesses("Legacy mini @ amba") == ["Legacy mini @ amba"]
    assert parse_guesses("Legacy mini@amba") == ["Legacy mini@amba"]
    assert parse_guesses("BLUE FANTASY Music Pub & Bar") == ["BLUE FANTASY Music Pub & Bar"]
    assert parse_guesses("Oh! Shake It!") == ["Oh! Shake It!"]
    assert parse_guesses("Simple Urban+") == ["Simple Urban+"]
    assert parse_guesses("25×40藝文空間") == ["25×40藝文空間"]
    assert parse_guesses("臺南夏日音樂節-將軍吼") == ["臺南夏日音樂節-將軍吼"]
    assert parse_guesses("肆·我 MOI.Lab") == ["肆·我", "MOI.Lab"]
    assert parse_guesses("宅·J") == ["宅·J"]
    assert parse_guesses("ＭＵＳＩＣ ＆ ＢＡＲ") == ["MUSIC & BAR"]


def test_parse_accepts_long_english_names() -> None:
    name = "New Taipei City Industrial and Commercial Exhibition Center"
    assert parse_guesses(name) == [name]
    assert parse_guesses("A" * 64) == ["A" * 64]
    assert parse_guesses("A" * 65) == []


def test_parse_still_ignores_numbers_and_marks_on_their_own() -> None:
    assert parse_guesses("346") == []
    assert parse_guesses("板橋 123") == []
    assert parse_guesses("& Bar") == []
    assert parse_guesses("!rank") == []
    assert parse_guesses("板橋!") == []
    assert parse_guesses("3×4") == []
    assert parse_guesses("-") == []


def test_parse_accepts_digits_and_accents_in_english() -> None:
    assert parse_guesses("S2O") == ["S2O"]
    assert parse_guesses("Bogotá") == ["Bogotá"]
    assert parse_guesses("São Tomé") == ["São Tomé"]
    assert parse_guesses("Côte d'Ivoire") == ["Côte d'Ivoire"]


def test_parse_folds_fullwidth_and_decomposed_text() -> None:
    assert parse_guesses("ＬＥＧＡＣＹ") == ["LEGACY"]
    assert parse_guesses("Ｓ２Ｏ") == ["S2O"]
    assert parse_guesses("台大１０１") == ["台大101"]
    assert parse_guesses("Bogotá") == ["Bogotá"]
    # "a" followed by a combining acute accent becomes the single letter "á".
    assert parse_guesses("Bogotá") == ["Bogotá"]
    # A full-width space and full-width comma separate answers after NFKC.
    assert parse_guesses("板橋　三重") == ["板橋", "三重"]
    assert parse_guesses("板橋，三重") == ["板橋", "三重"]


def test_parse_accepts_mixed_script_token() -> None:
    assert parse_guesses("Legacy台中") == ["Legacy台中"]
    assert parse_guesses("西門 Legacy台中") == ["西門", "Legacy台中"]
    # A mixed token stands alone instead of joining the English words next to it.
    assert parse_guesses("Taipei Legacy台中 Banqiao") == ["Taipei", "Legacy台中", "Banqiao"]


def test_parse_accepts_long_school_names() -> None:
    assert parse_guesses("國立臺灣師範大學附屬高級中學") == ["國立臺灣師範大學附屬高級中學"]
    assert parse_guesses("一" * 20) == ["一" * 20]
    assert parse_guesses("一" * 21) == []


def test_parse_limits_mixed_token_length() -> None:
    assert parse_guesses("A" + "台" * 29) == ["A" + "台" * 29]
    assert parse_guesses("A" + "台" * 30) == []


def test_parse_ignores_empty_and_too_long() -> None:
    assert parse_guesses("   ") == []
    # 23 Chinese characters, over the 20-character limit.
    assert parse_guesses("這是一句很長很長的聊天內容啊真的是太長太長了吧") == []
    assert parse_guesses(" ".join(["板橋"] * 11)) == []


def test_record_counts_points_and_attempts() -> None:
    board = Scoreboard()
    board.record("livehouses", 1, "alice", 3)
    board.record("livehouses", 1, "alice", 0)
    stats = board.games["livehouses"][1]
    assert (stats.points, stats.correct, stats.attempts) == (3, 1, 2)


def test_repeats_are_counted_and_ranked() -> None:
    board = Scoreboard()
    board.record("livehouses", 1, "alice", 0, already=True)
    board.record("livehouses", 2, "bob", 0, already=True)
    board.record("livehouses", 2, "bob", 0, already=True)
    board.record("livehouses", 2, "bob", 0)  # wrong answer, not a repeat
    board.record("livehouses", 3, "carol", 1)
    assert [(s.name, s.repeats) for _, s in board.top_repeats("livehouses")] == [("bob", 2), ("alice", 1)]
    # Players with only repeats have no points and stay off the main ranking.
    assert [s.name for _, s in board.top("livehouses")] == ["carol"]


def test_old_records_without_repeats_load(tmp_path: Path) -> None:
    path = tmp_path / "scores.json"
    data = {"version": 2, "games": {"livehouses": {"1": {"name": "alice", "points": 1, "correct": 1, "attempts": 1}}}}
    path.write_text(json.dumps(data), encoding="utf-8")
    assert Scoreboard(path).games["livehouses"][1].repeats == 0


def test_games_are_scored_separately() -> None:
    board = Scoreboard()
    board.record("universities", 1, "alice", 5)
    board.record("livehouses", 2, "bob", 1)
    assert [s.name for _, s in board.top("universities")] == ["alice"]
    assert [s.name for _, s in board.top("livehouses")] == ["bob"]
    assert board.top("metro") == []


def test_top_orders_by_points_then_correct() -> None:
    board = Scoreboard()
    board.record("livehouses", 1, "alice", 1)
    board.record("livehouses", 1, "alice", 1)
    board.record("livehouses", 2, "bob", 2)
    board.record("livehouses", 3, "carol", 0)
    ranked = [s.name for _, s in board.top("livehouses")]
    # alice and bob tie on points; alice has more correct guesses. carol has 0 points.
    assert ranked == ["alice", "bob"]


def test_persistence_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "scores.json"
    board = Scoreboard(path)
    board.record("metro", 42, "臺北人", 2)
    reloaded = Scoreboard(path)
    assert reloaded.games["metro"][42].name == "臺北人"
    assert reloaded.games["metro"][42].points == 2


def test_old_flat_file_moves_to_mixed(tmp_path: Path) -> None:
    path = tmp_path / "scores.json"
    old = {"7": {"name": "EEO", "points": 70, "correct": 70, "attempts": 129}}
    path.write_text(json.dumps(old), encoding="utf-8")
    board = Scoreboard(path)
    assert board.games[LEGACY_GAME][7].points == 70
    board.record("livehouses", 7, "EEO", 1)
    # After the next save the file is in the new format and keeps the old scores.
    reloaded = Scoreboard(path)
    assert reloaded.games[LEGACY_GAME][7].points == 70
    assert reloaded.games["livehouses"][7].points == 1


def test_corrupt_file_is_backed_up(tmp_path: Path) -> None:
    path = tmp_path / "scores.json"
    path.write_text("{not json", encoding="utf-8")
    board = Scoreboard(path)
    assert board.games == {}
    assert (tmp_path / "scores.json.bad").read_text(encoding="utf-8") == "{not json"


def test_reset_one_game_keeps_others(tmp_path: Path) -> None:
    path = tmp_path / "scores.json"
    board = Scoreboard(path)
    board.record("livehouses", 1, "alice", 1)
    board.record("metro", 1, "alice", 1)
    board.reset("livehouses")
    assert set(Scoreboard(path).games) == {"metro"}


def test_reset_all_clears_file(tmp_path: Path) -> None:
    path = tmp_path / "scores.json"
    board = Scoreboard(path)
    board.record("livehouses", 1, "alice", 1)
    board.reset()
    assert Scoreboard(path).games == {}


def test_top_all_sums_games_and_skips_mixed() -> None:
    board = Scoreboard()
    board.record("universities", 1, "alice", 3)
    board.record("world", 1, "alice", 2)
    board.record("world", 2, "bob", 4)
    board.record(LEGACY_GAME, 2, "bob", 50)
    assert [(s.name, s.points) for _, s in board.top_all()] == [("alice", 5), ("bob", 4)]
    assert board.games["world"][1].points == 2  # stored data untouched


def test_top_all_adds_every_counter_and_keeps_the_latest_name() -> None:
    board = Scoreboard()
    board.record("livehouses", 1, "old name", 2)
    board.record("livehouses", 1, "old name", 0, already=True)
    board.record("world", 1, "new name", 1)
    board.record("world", 1, "new name", 0)
    [(user_id, total)] = board.top_all()
    assert user_id == 1
    assert (total.name, total.points, total.correct, total.attempts, total.repeats) == ("new name", 3, 2, 4, 1)


def test_top_all_can_include_mixed_and_ignores_players_without_points() -> None:
    board = Scoreboard()
    board.record(LEGACY_GAME, 1, "alice", 7)
    board.record("livehouses", 2, "bob", 0)
    assert [s.name for _, s in board.top_all()] == []
    assert [s.name for _, s in board.top_all(exclude=())] == ["alice"]
