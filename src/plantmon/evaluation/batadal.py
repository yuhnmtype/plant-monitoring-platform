"""Integrity checks of the BATADAL files and attack lists (docs/specs/m4.md, BATADAL detail 6).

BATADAL is a public benchmark of simulated data. Column names, row counts, timestamps and hashes
are data in docs/benchmarks/batadal-files.json, never in this module. Every check raises
ValueError on failure; any failure refuses the run. The label column is dropped on reading, so
no detector sees it.

Run: python -m plantmon.evaluation.batadal
"""

import csv
import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

RECORD = Path("docs/benchmarks/batadal-files.json")
FOLDER = Path("data/external/batadal")
TIME_FORMAT = "%d/%m/%y %H"
LIST_TIME_FORMAT = "%Y-%m-%d %H:%M"
STEP = timedelta(hours=1)
LIST_ROWS = 7
MIN_GAP = timedelta(hours=28)  # 24 h + 4 h, the eligibility rule


@dataclass(frozen=True)
class Table:
    stamps: list[datetime]
    names: list[str]
    values: np.ndarray  # rows x sensors, label column removed


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check_sha256(path: Path, expected: str) -> None:
    actual = sha256_file(path)
    if actual != expected:
        raise ValueError(f"{Path(path).name}: SHA-256 {actual} differs from {expected}")


def check_header(header: list[str], record: dict) -> bool:
    """The time column, then the recorded sensors in order; the label column may close the row.

    Returns whether the label column is present."""
    names = [name.strip() for name in header]
    expected = [record["time_column"], *record["sensors"]]
    has_label = names[len(expected):] == [record["label_column"]]
    if names[: len(expected)] != expected or len(names) != len(expected) + has_label:
        raise ValueError(f"header differs from the recorded one: {names}")
    return has_label


def parse_time(text: str) -> datetime:
    return datetime.strptime(text.strip(), TIME_FORMAT)


def check_time(stamps: list[datetime], rows: int, first: str, last: str) -> None:
    if len(stamps) != rows:
        raise ValueError(f"{len(stamps)} rows, expected {rows}")
    if stamps[0] != parse_time(first) or stamps[-1] != parse_time(last):
        raise ValueError(f"time range {stamps[0]} to {stamps[-1]}, expected {first} to {last}")
    steps = {b - a for a, b in zip(stamps, stamps[1:])}
    if steps != {STEP}:
        raise ValueError(f"time steps are not all 1 h: {sorted(steps)}")


def check_values(values: np.ndarray) -> None:
    bad = ~np.isfinite(values)
    if bad.any():
        raise ValueError(f"{int(bad.sum())} readings are not finite")


def constant_columns(table: Table) -> list[str]:
    constant = (table.values == table.values[0]).all(axis=0)
    return [name for name, flag in zip(table.names, constant) if flag]


def check_constant(found: list[str], recorded: list[str]) -> None:
    if sorted(found) != sorted(recorded):
        raise ValueError(f"constant columns {found} differ from the recorded {recorded}")


def read_table(path: Path, record: dict) -> Table:
    """Read one file after its header check; the label column is dropped here."""
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    has_label = check_header(rows[0], record)
    body = [row[:-1] if has_label else row for row in rows[1:] if row]
    stamps = [parse_time(row[0]) for row in body]
    values = np.array([[float(cell) for cell in row[1:]] for row in body], dtype=float)
    return Table(stamps, list(record["sensors"]), values)


def read_list(path: Path) -> list[tuple[int, datetime, datetime]]:
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != ["attack_id", "start", "end"]:
            raise ValueError(f"list columns {reader.fieldnames}, expected attack_id,start,end")
        return [
            (
                int(row["attack_id"]),
                datetime.strptime(row["start"], LIST_TIME_FORMAT),
                datetime.strptime(row["end"], LIST_TIME_FORMAT),
            )
            for row in reader
        ]


def check_list(intervals, first: datetime, last: datetime) -> None:
    """7 rows, start <= end (end hour included), sorted, gaps >= 28 h, inside [first, last]."""
    if len(intervals) != LIST_ROWS:
        raise ValueError(f"{len(intervals)} attacks, expected {LIST_ROWS}")
    for attack_id, start, end in intervals:
        if start > end:
            raise ValueError(f"attack {attack_id}: start {start} after end {end}")
        if start < first or end > last:
            raise ValueError(f"attack {attack_id} outside the file's range {first} to {last}")
    for (_, _, end), (attack_id, start, _) in zip(intervals, intervals[1:]):
        # the gap runs from the hour after the included end to the next start
        if start - (end + STEP) < MIN_GAP:
            raise ValueError(f"attack {attack_id} starts {start - end - STEP} after the one before")


def interval_mask(stamps: list[datetime], intervals) -> np.ndarray:
    """True where a timestamp lies in some [start, end + 1 h)."""
    times = np.array(stamps, dtype="datetime64[h]")
    mask = np.zeros(len(times), dtype=bool)
    for _, start, end in intervals:
        mask |= (times >= np.datetime64(start, "h")) & (times < np.datetime64(end + STEP, "h"))
    return mask


def file_hashes(record: dict) -> dict[str, str]:
    hashes = {path.rsplit("/", 1)[1]: sha for path, sha in record["downloads"].items()}
    hashes[record["zip_member"]["name"]] = record["zip_member"]["sha256"]
    return hashes


def run_checks(record: dict, folder: Path = FOLDER) -> list[tuple[str, str, str]]:
    """Every check on the three files and on the lists that exist: (file, check, outcome)."""
    results = []

    def attempt(what: str, check: str, action) -> None:
        try:
            action()
            results.append((what, check, "pass"))
        except (ValueError, OSError) as error:
            results.append((what, check, f"FAIL: {error}"))

    hashes = file_hashes(record)
    for key, entry in record["files"].items():
        path = folder / entry["file"]
        attempt(key, "hash", lambda: check_sha256(path, hashes[entry["file"]]))
        try:
            table = read_table(path, record)
        except (ValueError, OSError) as error:
            results.append((key, "header", f"FAIL: {error}"))
            continue
        results.append((key, "header", "pass"))
        rows, first, last = entry["rows"], entry["first"], entry["last"]
        attempt(key, "time", lambda: check_time(table.stamps, rows, first, last))
        attempt(key, "values", lambda: check_values(table.values))
        if key == "dataset03":
            found, recorded = constant_columns(table), record["constant_columns"]
            attempt(key, "constant columns", lambda: check_constant(found, recorded))
        if entry["list"] is None:
            continue
        if not Path(entry["list"]).exists():
            results.append((key, "list", f"absent: {entry['list']}"))
            continue
        start, end = parse_time(first), parse_time(last)
        attempt(key, "list", lambda: check_list(read_list(Path(entry["list"])), start, end))
    return results


def main() -> None:
    results = run_checks(json.loads(RECORD.read_text(encoding="utf-8")))
    for what, check, outcome in results:
        print(f"{what:10} {check:17} {outcome}")
    if any(outcome.startswith("FAIL") for _, _, outcome in results):
        sys.exit("integrity check failed; the run is refused")


if __name__ == "__main__":
    main()
