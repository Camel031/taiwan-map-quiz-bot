"""Validate the hand-reviewed lists of live music venues and music festivals (CSV).

Usage (from the project root):
    python3.11 tools/validate_review_lists.py data/review/livehouses.csv data/review/festivals.csv

The list type comes from the file name: names starting with "livehouses" are checked as
venues, names starting with "festivals" as festivals. Every error names the line where the
record starts and the column, so it can be fixed in a spreadsheet or editor. The exit code is
1 when any file has an error (or cannot be read), 0 otherwise.

File format (UTF-8, a BOM is accepted; the first line holds the column names in any order;
multi-value cells use "|" between items; checked_on is YYYY-MM-DD, and Excel's YYYY/M/D is
accepted too):

    livehouses.csv  id,name,aliases,brand,branch,category,city,address,evidence,checked_on,
                    sources,uncertain,keep,notes
    festivals.csv   id,name,aliases,genre,main_venue,city,first_year,last_year,status,
                    sources,uncertain,keep,notes

The rules are listed next to the checks below. Importable API: validate_livehouses(path) and
validate_festivals(path) return a list of error messages, empty when the file passes.
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
# Running "python tools/validate_review_lists.py" puts tools/ on the path, not the project root.
sys.path.insert(0, str(ROOT))

from textnorm import norm  # noqa: E402

# The 22 counties and cities, written with 臺. They match COUNTYNAME in
# games/universities/counties-10t.json after 台 -> 臺 (a test pins both).
CITIES: tuple[str, ...] = (
    "臺北市", "新北市", "桃園市", "臺中市", "臺南市", "高雄市", "基隆市", "新竹市",
    "嘉義市", "新竹縣", "苗栗縣", "彰化縣", "南投縣", "雲林縣", "嘉義縣", "屏東縣",
    "宜蘭縣", "花蓮縣", "臺東縣", "澎湖縣", "金門縣", "連江縣",
)  # fmt: skip

LIVEHOUSE_COLUMNS: tuple[str, ...] = (
    "id", "name", "aliases", "brand", "branch", "category", "city", "address",
    "evidence", "checked_on", "sources", "uncertain", "keep", "notes",
)  # fmt: skip
FESTIVAL_COLUMNS: tuple[str, ...] = (
    "id", "name", "aliases", "genre", "main_venue", "city", "first_year", "last_year",
    "status", "sources", "uncertain", "keep", "notes",
)  # fmt: skip

CATEGORIES = ("livehouse", "large_venue", "arena", "bar")
GENRES = ("rock", "indie", "electronic", "jazz", "indigenous", "pop", "hiphop", "mixed", "other")
STATUSES = ("active", "ended")
YES_NO = ("Y", "N")

MIN_YEAR = 1980
MAX_YEAR = 2026
# A festival marked "active" must have run in this year or later.
ACTIVE_SINCE = 2024

_ISO_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
# What Excel (zh-TW locale) writes back for 2026-11-02: month and day may lose their leading zero.
_SLASH_DATE = re.compile(r"([0-9]{4})/([0-9]{1,2})/([0-9]{1,2})")
_YEAR = re.compile(r"[0-9]{4}")


@dataclass
class _Scan:
    """State shared by the rows of one file, plus the errors of the row being checked."""

    columns: tuple[str, ...]
    # (line, message) pairs; _validate() sorts them by line before returning the messages.
    errors: list[tuple[int, str]] = field(default_factory=list)
    line: int = 0
    pending: list[tuple[int, str]] = field(default_factory=list)
    id_lines: dict[str, int] = field(default_factory=dict)
    # norm(name or alias) -> (line, column, original text) of the first record that uses it
    text_owners: dict[str, tuple[int, str, str]] = field(default_factory=dict)
    # (line, row) of every record that has the right number of fields, for the whole-file rules
    records: list[tuple[int, dict[str, str]]] = field(default_factory=list)

    def error(self, column: str, message: str) -> None:
        """Record an error for the current record; flush_row() sorts them by column."""
        self.pending.append((self.columns.index(column), f"line {self.line}: column '{column}': {message}"))

    def row_error(self, message: str) -> None:
        self.errors.append((self.line, f"line {self.line}: {message}"))

    def error_at(self, line: int, column: str, message: str) -> None:
        """Record an error for an earlier record, found by a whole-file rule."""
        self.errors.append((line, f"line {line}: column '{column}': {message}"))

    def flush_row(self) -> None:
        ordered = sorted(self.pending, key=lambda item: item[0])
        self.errors.extend((self.line, message) for _, message in ordered)
        self.pending.clear()


Row = dict[str, str]


@dataclass(frozen=True)
class _ListSpec:
    columns: tuple[str, ...]
    check_row: Callable[[_Scan, Row], None]
    # Rules that need every record, run once after the last row is read.
    check_file: Callable[[_Scan], None] | None = None


# --- checks shared by both lists ---------------------------------------------------------


def _check_choice(scan: _Scan, row: Row, column: str, allowed: Sequence[str]) -> None:
    value = row[column]
    if value in allowed:
        return
    options = ", ".join(allowed)
    if value == "":
        scan.error(column, f"is required (one of: {options})")
    else:
        scan.error(column, f"{value!r} is not one of: {options}")


def _check_id(scan: _Scan, row: Row) -> None:
    """Rule: id is required and not used twice (spaces around it are ignored)."""
    value = row["id"].strip()
    if not value:
        scan.error("id", "is required")
        return
    first = scan.id_lines.setdefault(value, scan.line)
    if first != scan.line:
        scan.error("id", f"duplicate id {value!r}, already used on line {first}")


def _claimed_texts(row: Row) -> list[tuple[str, str]]:
    """Return (column, text) for the name and every non-empty alias of a record."""
    claimed: list[tuple[str, str]] = []
    if row["name"].strip():
        claimed.append(("name", row["name"]))
    claimed.extend(("aliases", item) for item in row["aliases"].split("|") if item.strip())
    return claimed


def _check_names(scan: _Scan, row: Row) -> None:
    """Rule: name is required; across the file no two records may share a name or alias.

    Names and aliases are compared with textnorm.norm, so case, spaces and 台/臺 do not
    make two spellings different. A record may repeat its own name among its aliases.
    Branches of one brand are told apart by their names (and brand + branch), so two
    branches with the same name are a clash like any other. The brand rules that need the
    whole file are in _check_brands.
    """
    if not row["name"].strip():
        scan.error("name", "is required")
    if row["aliases"].strip() and any(not item.strip() for item in row["aliases"].split("|")):
        scan.error("aliases", "has an empty item (check for '||' or a trailing '|')")

    seen_in_row: set[str] = set()
    for column, text in _claimed_texts(row):
        key = norm(text)
        if key in seen_in_row:
            continue
        seen_in_row.add(key)
        owner = scan.text_owners.get(key)
        if owner is None:
            scan.text_owners[key] = (scan.line, column, text)
            continue
        owner_line, owner_column, owner_text = owner
        scan.error(
            column,
            f"{text!r} is the same as {owner_text!r} ({owner_column} on line {owner_line}) "
            f"once case, spaces and 台/臺 are ignored",
        )


def _check_city(scan: _Scan, row: Row) -> None:
    """Rule: city is one of the 22 counties and cities, written with 臺."""
    value = row["city"]
    if value in CITIES:
        return
    if value == "":
        scan.error("city", "is required (one of the 22 county and city names, e.g. 臺北市)")
    elif value.replace("台", "臺") in CITIES:
        scan.error("city", f"{value!r} must be written with 臺: {value.replace('台', '臺')!r}")
    else:
        scan.error("city", f"{value!r} is not one of the 22 county and city names (e.g. 臺北市)")


def _is_http_url(text: str) -> bool:
    if not text or any(ch.isspace() for ch in text):
        return False
    try:
        parts = urlsplit(text)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def _check_sources(scan: _Scan, row: Row) -> None:
    """Rule: sources holds at least one http(s) URL; every "|"-separated item must be one."""
    value = row["sources"]
    if not value.strip():
        scan.error("sources", "needs at least one http(s) URL")
        return
    for item in value.split("|"):
        if not _is_http_url(item):
            scan.error("sources", f"{item!r} is not an http(s) URL")


def _check_flags(scan: _Scan, row: Row) -> None:
    """Rule: uncertain and keep are Y or N."""
    _check_choice(scan, row, "uncertain", YES_NO)
    _check_choice(scan, row, "keep", YES_NO)


# --- livehouses.csv ----------------------------------------------------------------------


def _check_livehouse(scan: _Scan, row: Row) -> None:
    _check_id(scan, row)
    _check_names(scan, row)
    _check_choice(scan, row, "category", CATEGORIES)
    _check_city(scan, row)
    _check_checked_on(scan, row)
    _check_sources(scan, row)
    _check_flags(scan, row)
    # Rule: a record with a brand also names its branch.
    if row["brand"].strip() and not row["branch"].strip():
        scan.error("branch", f"is required when brand is set (brand is {row['brand']!r})")


def _check_checked_on(scan: _Scan, row: Row) -> None:
    """Rule: checked_on is a real calendar date, written YYYY-MM-DD or YYYY/M/D (Excel's form)."""
    value = row["checked_on"]
    match = _ISO_DATE.fullmatch(value) or _SLASH_DATE.fullmatch(value)
    if not match:
        scan.error("checked_on", f"must be a date written YYYY-MM-DD or YYYY/M/D (both are accepted), got {value!r}")
        return
    year, month, day = (int(part) for part in match.groups())
    try:
        date(year, month, day)
    except ValueError:
        scan.error("checked_on", f"{value!r} is not a real calendar date (YYYY-MM-DD and YYYY/M/D are both accepted)")


def _check_brands(scan: _Scan) -> None:
    """Whole-file rules for chains: players type brand+branch joined, e.g. LegacyTera.

    - A bare brand shared by two or more rows is no answer, so no row may use it as a name
      or alias (a brand with a single row may).
    - brand+branch (compared with textnorm.norm) is an answer key of its row: it must be
      unique among rows, and no other row may use it as a name or alias. A row may use its
      own brand+branch as its name or alias.
    Errors are reported on name/aliases for the first rule and on branch for the second.
    """
    rows_by_line = dict(scan.records)
    brand_lines: dict[str, list[int]] = {}
    claims: dict[str, list[tuple[int, str, str]]] = {}  # norm(text) -> (line, column, text)
    for line, row in scan.records:
        if row["brand"].strip():
            brand_lines.setdefault(norm(row["brand"]), []).append(line)
        for column, text in _claimed_texts(row):
            claims.setdefault(norm(text), []).append((line, column, text))

    for brand_key, lines in brand_lines.items():
        if len(lines) < 2:
            continue
        branch_rows = [rows_by_line[line] for line in lines if rows_by_line[line]["branch"].strip()]
        reported: set[tuple[int, str]] = set()
        for line, column, text in claims.get(brand_key, []):
            if (line, column) in reported:
                continue
            reported.add((line, column))
            own = rows_by_line[line]
            same_brand = own if own["branch"].strip() and norm(own["brand"]) == brand_key else None
            example_row = same_brand or (branch_rows[0] if branch_rows else None)
            example = f", e.g. {_brand_plus_branch(example_row)!r}" if example_row else ""
            scan.error_at(
                line,
                column,
                f"{text!r} is the bare brand of {len(lines)} rows (lines {', '.join(map(str, lines))}); "
                f"players type brand+branch, so use that instead{example}",
            )

    first_with_key: dict[str, int] = {}
    for line, row in scan.records:
        if not row["brand"].strip() or not row["branch"].strip():
            continue
        label = _brand_plus_branch(row)
        key = norm(label)
        first = first_with_key.setdefault(key, line)
        if first != line:
            scan.error_at(
                line,
                "branch",
                f"brand+branch {label!r} is the same as the one on line {first} "
                f"once case, spaces and 台/臺 are ignored",
            )
            continue
        if key in {norm(text) for _, text in _claimed_texts(row)}:
            continue  # the row owns this key itself; _check_names already guards it
        # The row does not claim the key itself, so every claim on it comes from another row.
        users = dict.fromkeys(f"{text!r} ({column} on line {other})" for other, column, text in claims.get(key, []))
        if users:
            scan.error_at(
                line,
                "branch",
                f"brand+branch {label!r} is the same as {', '.join(users)} once case, spaces and 台/臺 are "
                f"ignored; players type brand+branch, so no other row may use it as a name or alias",
            )


def _brand_plus_branch(row: Row) -> str:
    return f"{row['brand'].strip()}{row['branch'].strip()}"


# --- festivals.csv -----------------------------------------------------------------------


def _check_festival(scan: _Scan, row: Row) -> None:
    _check_id(scan, row)
    _check_names(scan, row)
    _check_choice(scan, row, "genre", GENRES)
    _check_city(scan, row)
    first = _read_year(scan, row, "first_year")
    last = _read_year(scan, row, "last_year")
    _check_choice(scan, row, "status", STATUSES)
    _check_sources(scan, row)
    _check_flags(scan, row)
    # Rules that compare fields only run when the years themselves are valid.
    if first is not None and last is not None and last < first:
        scan.error("last_year", f"{last} is earlier than first_year {first}")
    if row["status"] == "active" and last is not None and last < ACTIVE_SINCE:
        scan.error("status", f"'active' needs last_year >= {ACTIVE_SINCE}, but last_year is {last}")


def _read_year(scan: _Scan, row: Row, column: str) -> int | None:
    """Rule: first_year and last_year are 4-digit years from MIN_YEAR to MAX_YEAR."""
    value = row[column]
    if value == "":
        scan.error(column, f"is required (a year from {MIN_YEAR} to {MAX_YEAR})")
        return None
    if not _YEAR.fullmatch(value) or not MIN_YEAR <= int(value) <= MAX_YEAR:
        scan.error(column, f"{value!r} is not a year from {MIN_YEAR} to {MAX_YEAR}")
        return None
    return int(value)


LIVEHOUSES = _ListSpec(LIVEHOUSE_COLUMNS, _check_livehouse, _check_brands)
FESTIVALS = _ListSpec(FESTIVAL_COLUMNS, _check_festival)


# --- reading a file ----------------------------------------------------------------------


def _check_header(header: list[str], columns: tuple[str, ...]) -> list[str]:
    errors: list[str] = []
    for name in dict.fromkeys(header):
        if header.count(name) > 1:
            errors.append(f"line 1: column '{name}': appears {header.count(name)} times in the header")
        elif name not in columns:
            errors.append(f"line 1: column '{name}': unknown column (expected {', '.join(columns)})")
    errors.extend(f"line 1: column '{name}': missing from the header" for name in columns if name not in header)
    return errors


def _validate(path: Path, spec: _ListSpec) -> tuple[int, list[str]]:
    """Check one file; return (number of records, errors)."""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        line = raw.count(b"\n", 0, exc.start) + 1
        return 0, [f"line {line}: file is not valid UTF-8 ({exc.reason} at byte {exc.start})"]

    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        return 0, ["line 1: file is empty, expected a header row"]
    header_errors = _check_header(header, spec.columns)
    if header_errors:
        return 0, header_errors

    scan = _Scan(spec.columns)
    records = 0
    last_line = reader.line_num
    while True:
        try:
            record = next(reader)
        except StopIteration:
            break
        except csv.Error as exc:
            scan.line = last_line + 1
            scan.row_error(f"malformed CSV ({exc})")
            break
        scan.line = last_line + 1  # first physical line of this record
        last_line = reader.line_num
        if not record:
            continue  # blank line
        records += 1
        if all(not cell.strip() for cell in record):
            scan.row_error("row is empty (delete it)")
        elif len(record) != len(header):
            scan.row_error(
                f"expected {len(header)} fields but found {len(record)} "
                f"(is a comma inside a field missing its quotes?)"
            )
        else:
            row = dict(zip(header, record))
            spec.check_row(scan, row)
            scan.flush_row()
            scan.records.append((scan.line, row))
    if spec.check_file is not None:
        spec.check_file(scan)
    # sorted() is stable, so the errors of one line keep their order.
    return records, [message for _, message in sorted(scan.errors, key=lambda item: item[0])]


def validate_livehouses(path: Path) -> list[str]:
    """Return the errors of a livehouses CSV; an empty list means it passes."""
    return _validate(path, LIVEHOUSES)[1]


def validate_festivals(path: Path) -> list[str]:
    """Return the errors of a festivals CSV; an empty list means it passes."""
    return _validate(path, FESTIVALS)[1]


# --- command line ------------------------------------------------------------------------


def _spec_for(path: Path) -> _ListSpec | None:
    name = path.name.lower()
    if name.startswith("livehouses"):
        return LIVEHOUSES
    if name.startswith("festivals"):
        return FESTIVALS
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the hand-reviewed venue and festival CSV lists.")
    parser.add_argument(
        "paths",
        nargs="+",
        type=Path,
        metavar="CSV",
        help="livehouses*.csv or festivals*.csv; the file name tells which rules apply",
    )
    args = parser.parse_args(argv)

    failed = False
    for path in args.paths:
        spec = _spec_for(path)
        if spec is None:
            print(f"{path}: file name must start with 'livehouses' or 'festivals' to pick the rules", file=sys.stderr)
            failed = True
            continue
        try:
            records, errors = _validate(path, spec)
        except OSError as exc:
            print(f"{path}: cannot read file ({exc})", file=sys.stderr)
            failed = True
            continue
        for error in errors:
            print(f"{path}: {error}", file=sys.stderr)
        if errors:
            failed = True
            print(f"{path}: {records} rows, {len(errors)} error(s)")
        else:
            print(f"{path}: {records} rows, OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
