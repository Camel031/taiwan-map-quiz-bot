import json
from pathlib import Path

from textnorm import norm

CASES_JSON = Path(__file__).resolve().parent.parent / "games/shared/norm_cases.json"


def test_norm_matches_shared_cases() -> None:
    cases = json.loads(CASES_JSON.read_text(encoding="utf-8"))
    assert cases, "shared cases must not be empty"
    for raw, expected in cases:
        assert norm(raw) == expected, raw
