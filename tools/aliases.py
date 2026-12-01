"""Derived short names for the live house and festival builds.

Players type everyday short names ("大巨蛋", "濱海") that a reviewed list cannot foresee. Both builds therefore derive
extra answers from every explicit spelling of a row:

    1. Script parts: split on whitespace and group consecutive Chinese-only words and consecutive Latin-only
       words ("Revolver 左輪手槍" -> "Revolver", "左輪手槍"). A word that mixes scripts ("Legacy台中") stays whole.
    2. Suffix stripping (the kind of place or event), a leading county or city name stripping, and, for
       festivals, swapping the ending 音樂祭 / 音樂節 / 音樂季 for the other two. All steps repeat until nothing new
       appears, and the original text is kept as well.
    3. Filtering: a key (the normalized candidate) needs two characters when it has Chinese and three otherwise,
       and may not be a generic word or a bare county or city name.

derive_aliases then applies the collision rules, so a derived key never takes an answer away from anyone:
    - a key equal to an explicit answer of another row is dropped;
    - a key derived by two or more rows is dropped from all of them.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from textnorm import norm

__all__ = [
    "FESTIVAL_RULES",
    "LIVEHOUSE_RULES",
    "DeriveRules",
    "DerivedAliases",
    "derive_aliases",
    "derive_keys",
    "script_parts",
]

# A leading county or city name is removed (the longest match first).
PLACE_PREFIXES: tuple[str, ...] = (
    "臺北市", "台北市", "臺北", "台北", "新北市", "新北", "桃園市", "桃園", "臺中市", "台中市", "臺中", "台中",
    "臺南市", "台南市", "臺南", "台南", "高雄市", "高雄", "基隆", "新竹", "竹北", "嘉義", "屏東", "花蓮", "臺東",
    "台東", "宜蘭", "苗栗", "彰化", "南投", "雲林", "澎湖", "金門",
)  # fmt: skip

LIVEHOUSE_ZH_SUFFIXES: tuple[str, ...] = (
    "音樂藝文展演空間", "文創展演空間", "藝文展演空間", "音樂展演空間", "多功能展演館", "展演空間", "展演中心",
    "展演館", "藝文空間", "音樂空間", "音樂餐廳", "音樂酒吧", "爵士酒吧", "餐酒館", "酒吧", "咖啡館", "咖啡",
)  # fmt: skip
LIVEHOUSE_EN_SUFFIXES: tuple[str, ...] = (
    "live house", "livehouse", "live space", "live bar", "music bar", "music pub", "bar", "cafe", "café", "pub",
    "lounge", "restaurant",
)  # fmt: skip
FESTIVAL_ZH_SUFFIXES: tuple[str, ...] = (
    "搖滾音樂祭", "海洋音樂祭", "海洋音樂季", "國際音樂節", "音樂藝術節", "音樂嘉年華", "音樂祭", "音樂節", "音樂季",
    "嘉年華", "祭", "節", "季",
)  # fmt: skip
FESTIVAL_EN_SUFFIXES: tuple[str, ...] = ("music festival", "festival", "fest")
FESTIVAL_ENDINGS: tuple[str, ...] = ("音樂祭", "音樂節", "音樂季")

# Generic words that would match too many things; compared after norm. Bare county and city names are generic too.
_GENERIC_WORDS: tuple[str, ...] = (
    "live", "music", "house", "space", "bar", "cafe", "the", "jazz", "pub", "club", "studio", "festival", "fest",
    "livehouse", "lounge", "restaurant", "音樂", "空間", "展演", "酒吧", "咖啡", "餐廳", "劇場", "體育館", "展覽館",
    "巨蛋", "音樂節", "音樂祭", "音樂季", "嘉年華", "搖滾", "海洋", "國際", "爵士",
)  # fmt: skip
STOPLIST: frozenset[str] = frozenset(norm(word) for word in (*_GENERIC_WORDS, *PLACE_PREFIXES))

MIN_CHINESE_LENGTH = 2
MIN_OTHER_LENGTH = 3

_CJK = re.compile(r"[㐀-䶿一-鿿]")
_CHINESE_ONLY = re.compile(r"[㐀-䶿一-鿿]+")


@dataclass(frozen=True)
class DeriveRules:
    """What one game strips from names: Chinese and English suffixes, and whether festival endings are swapped."""

    zh_suffixes: tuple[str, ...]
    en_suffixes: tuple[str, ...]
    swap_endings: bool = False


LIVEHOUSE_RULES = DeriveRules(LIVEHOUSE_ZH_SUFFIXES, LIVEHOUSE_EN_SUFFIXES)
FESTIVAL_RULES = DeriveRules(FESTIVAL_ZH_SUFFIXES, FESTIVAL_EN_SUFFIXES, swap_endings=True)


@dataclass(frozen=True)
class DerivedAliases:
    # Row id -> derived keys that were kept (normalized, no duplicates, none of them an explicit answer of the row).
    keys: dict[str, list[str]]
    # Derived key dropped by a collision -> ids of the rows that derived it.
    dropped: dict[str, list[str]]

    @property
    def added(self) -> int:
        return sum(len(keys) for keys in self.keys.values())


# --- one text ----------------------------------------------------------------------------


def script_parts(text: str) -> list[str]:
    """Groups of consecutive Chinese-only words and of consecutive Latin-only words; a mixed word stays whole."""
    groups: list[tuple[str, list[str]]] = []
    for word in text.split():
        has_chinese = _CJK.search(word) is not None
        kind = "mixed" if has_chinese and not _CHINESE_ONLY.fullmatch(word) else "zh" if has_chinese else "latin"
        if kind != "mixed" and groups and groups[-1][0] == kind:
            groups[-1][1].append(word)
        else:
            groups.append((kind, [word]))
    return [" ".join(words) for _, words in groups]


def _steps(text: str, rules: DeriveRules) -> list[str]:
    """The texts one transformation away from text; empty results are left out."""
    found: list[str] = []
    prefix = next((p for p in sorted(PLACE_PREFIXES, key=len, reverse=True) if text.startswith(p)), None)
    if prefix is not None:
        rest = text[len(prefix) :]
        # 嘉義市搖滾音樂祭: the list has 嘉義, so the 市 or 縣 that follows belongs to the place name.
        found.append(rest[1:] if rest[:1] in ("市", "縣") else rest)
    found.extend(text[: -len(suffix)] for suffix in rules.zh_suffixes if text.endswith(suffix))
    lowered = text.lower()
    for suffix in rules.en_suffixes:
        # Whole words only: "Cool Bar" and "藝耕Live House" lose their last words, "Crowbar" does not.
        if lowered.endswith(suffix) and len(text) > len(suffix):
            before = text[-len(suffix) - 1]
            if not (before.isascii() and before.isalnum()):
                found.append(text[: -len(suffix)])
    if rules.swap_endings:
        ending = next((e for e in FESTIVAL_ENDINGS if text.endswith(e)), None)
        if ending is not None:
            found.extend(text[: -len(ending)] + other for other in FESTIVAL_ENDINGS if other != ending)
    return [item.strip() for item in found if item.strip()]


def _variants(candidate: str, rules: DeriveRules) -> list[str]:
    """The candidate and everything reachable from it by repeated steps, in discovery order."""
    seen: dict[str, None] = {candidate: None}
    queue = [candidate]
    while queue:
        for item in _steps(queue.pop(0), rules):
            if item not in seen:
                seen[item] = None
                queue.append(item)
    return list(seen)


def _is_usable(key: str) -> bool:
    minimum = MIN_CHINESE_LENGTH if _CJK.search(key) else MIN_OTHER_LENGTH
    return len(key) >= minimum and key not in STOPLIST


def derive_keys(texts: Iterable[str], rules: DeriveRules) -> list[str]:
    """Normalized short names of the texts, without duplicates, in a fixed order. The texts' own keys may appear."""
    keys: dict[str, None] = {}
    for text in texts:
        for candidate in (text, *script_parts(text)):
            for variant in _variants(candidate, rules):
                key = norm(variant)
                if _is_usable(key):
                    keys[key] = None
    return list(keys)


# --- all rows ----------------------------------------------------------------------------


def derive_aliases(
    sources: Mapping[str, Iterable[str]],
    explicit: Mapping[str, Iterable[str]],
    rules: DeriveRules,
    *,
    blocked: Iterable[str] = (),
    skip: Callable[[str, str], bool] | None = None,
) -> DerivedAliases:
    """Derive keys for every row and drop the ones that collide.

    sources   row id -> the spellings to derive from
    explicit  row id -> every explicit answer key of the row (also those removed as ambiguous)
    blocked   keys nobody may get (for example the bare brand of a chain with several branches)
    skip      skip(row id, key) is True for a key that row may not have (for example one that leaks a hint)
    """
    owners: dict[str, set[str]] = {}
    for rid, keys in explicit.items():
        for key in keys:
            owners.setdefault(key, set()).add(rid)
    blocked_keys = set(blocked)

    producers: dict[str, list[str]] = {}
    dropped: dict[str, list[str]] = {}
    for rid, texts in sources.items():
        for key in derive_keys(texts, rules):
            if key in blocked_keys or (skip is not None and skip(rid, key)) or owners.get(key) == {rid}:
                continue
            if key in owners:
                dropped.setdefault(key, []).append(rid)
            else:
                producers.setdefault(key, []).append(rid)

    kept: dict[str, list[str]] = {rid: [] for rid in sources}
    for key, ids in producers.items():
        if len(ids) >= 2:
            dropped.setdefault(key, []).extend(ids)
        else:
            kept[ids[0]].append(key)
    return DerivedAliases(kept, {key: sorted(ids) for key, ids in sorted(dropped.items())})
