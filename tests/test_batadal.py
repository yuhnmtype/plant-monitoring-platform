"""Integrity checks of the public-benchmark files, on synthetic files only (m4 spec, detail 6)."""

import hashlib
from datetime import datetime, timedelta

import numpy as np
import pytest

from plantmon.evaluation import batadal

H = timedelta(hours=1)
T0 = datetime(2020, 1, 1)
RECORD = {
    "time_column": "TIME",
    "label_column": "LABEL",
    "sensors": ["a", "b", "c"],
    "constant_columns": ["c"],
}


def stamps(n, start=T0):
    return [start + i * H for i in range(n)]


def write_csv(path, header, rows):
    lines = [",".join(header)] + [",".join(str(v) for v in row) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def good_rows(n=5, label=True):
    rows = []
    for i, t in enumerate(stamps(n)):
        row = [t.strftime("%d/%m/%y %H"), i * 0.5, 1 - i, 7]
        rows.append(row + [i % 2] if label else row)
    return rows


def intervals(gap_hours=30, n=7, length=3):
    out, start = [], T0
    for attack_id in range(1, n + 1):
        out.append((attack_id, start, start + (length - 1) * H))
        start += (length + gap_hours) * H
    return out


# reading and header


def test_label_column_is_dropped_on_reading(tmp_path):
    path = write_csv(tmp_path / "f.csv", [" TIME", " a", "b ", "c", " LABEL"], good_rows())
    table = batadal.read_table(path, RECORD)
    assert table.names == ["a", "b", "c"]
    assert table.values.shape == (5, 3)
    np.testing.assert_array_equal(table.values[:, 0], [0, 0.5, 1, 1.5, 2])
    assert table.stamps == stamps(5)


def test_file_without_label_column_is_read(tmp_path):
    path = write_csv(tmp_path / "f.csv", ["TIME", "a", "b", "c"], good_rows(label=False))
    assert batadal.read_table(path, RECORD).values.shape == (5, 3)


@pytest.mark.parametrize(
    "header",
    [
        ["TIME", "a", "c", "b", "LABEL"],  # order
        ["TIME", "a", "b", "x", "LABEL"],  # name
        ["TIME", "a", "b", "c", "LABEL", "d"],  # extra column
        ["TIME", "a", "b"],  # missing column
        ["DATE", "a", "b", "c"],  # time column
    ],
)
def test_header_refused(header):
    with pytest.raises(ValueError, match="header"):
        batadal.check_header(header, RECORD)


# time


def test_time_passes():
    batadal.check_time(stamps(4), 4, "01/01/20 00", "01/01/20 03")


def test_time_parses_day_first():
    assert batadal.parse_time("04/07/16 13") == datetime(2016, 7, 4, 13)


def test_row_count_refused():
    with pytest.raises(ValueError, match="rows"):
        batadal.check_time(stamps(4), 5, "01/01/20 00", "01/01/20 03")


def test_first_or_last_timestamp_refused():
    with pytest.raises(ValueError, match="time range"):
        batadal.check_time(stamps(4), 4, "01/01/20 00", "01/01/20 04")


@pytest.mark.parametrize(
    "times",
    [
        [T0, T0 + H, T0 + 3 * H, T0 + 4 * H],  # a missing hour
        [T0, T0 + H, T0 + H, T0 + 2 * H, T0 + 4 * H],  # a repeated hour
        [T0, T0 + 2 * H, T0 + H, T0 + 3 * H, T0 + 4 * H],  # not increasing
    ],
)
def test_step_other_than_one_hour_refused(times):
    with pytest.raises(ValueError, match="1 h"):
        batadal.check_time(times, len(times), "01/01/20 00", "01/01/20 04")


# values and constant columns


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
def test_non_finite_value_refused(bad):
    values = np.ones((3, 2))
    values[1, 1] = bad
    with pytest.raises(ValueError, match="not finite"):
        batadal.check_values(values)


def test_constant_columns_found():
    table = batadal.Table(stamps(3), ["a", "b", "c"], np.array([[1, 2, 7], [2, 2, 7], [3, 2, 7.0]]))
    assert batadal.constant_columns(table) == ["b", "c"]


def test_constant_columns_other_than_recorded_refused():
    batadal.check_constant(["c"], ["c"])
    with pytest.raises(ValueError, match="constant columns"):
        batadal.check_constant(["b", "c"], ["c"])


# hashes


def test_hash_refused(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(b"abc")
    batadal.check_sha256(path, hashlib.sha256(b"abc").hexdigest())
    with pytest.raises(ValueError, match="SHA-256"):
        batadal.check_sha256(path, hashlib.sha256(b"abd").hexdigest())


# lists


def test_list_passes_at_the_smallest_gap():
    rows = intervals(gap_hours=28)
    batadal.check_list(rows, T0, rows[-1][2])


def test_list_row_count_refused():
    rows = intervals(n=6)
    with pytest.raises(ValueError, match="attacks, expected 7"):
        batadal.check_list(rows, T0, rows[-1][2])


def test_list_start_after_end_refused():
    rows = intervals()
    rows[3] = (4, rows[3][2] + H, rows[3][2])
    with pytest.raises(ValueError, match="after end"):
        batadal.check_list(rows, T0, rows[-1][2])


def test_list_gap_below_28_hours_refused():
    rows = intervals(gap_hours=27)
    with pytest.raises(ValueError, match="after the one before"):
        batadal.check_list(rows, T0, rows[-1][2])


@pytest.mark.parametrize("swap", [True, False])
def test_list_unsorted_or_overlapping_refused(swap):
    rows = intervals()
    if swap:
        rows[2], rows[3] = rows[3], rows[2]
    else:
        rows[3] = (4, rows[2][2], rows[3][2])  # starts at the included end of attack 3
    with pytest.raises(ValueError, match="after the one before"):
        batadal.check_list(rows, T0, rows[-1][2])


def test_list_outside_file_range_refused():
    rows = intervals()
    with pytest.raises(ValueError, match="outside"):
        batadal.check_list(rows, T0 + H, rows[-1][2])
    with pytest.raises(ValueError, match="outside"):
        batadal.check_list(rows, T0, rows[-1][2] - H)


def test_list_file_read_and_columns_refused(tmp_path):
    row = [[1, "2020-01-01 05:00", "2020-01-02 00:00"]]
    path = write_csv(tmp_path / "l.csv", ["attack_id", "start", "end"], row)
    assert batadal.read_list(path) == [(1, T0 + 5 * H, T0 + 24 * H)]
    wrong = write_csv(tmp_path / "w.csv", ["id", "start", "end"], row)
    with pytest.raises(ValueError, match="list columns"):
        batadal.read_list(wrong)


def test_interval_mask_includes_the_end_hour():
    mask = batadal.interval_mask(stamps(8), [(1, T0 + 2 * H, T0 + 4 * H)])
    assert mask.tolist() == [False, False, True, True, True, False, False, False]


# the whole run


def test_run_checks_reports_every_check(tmp_path):
    rows = good_rows()
    path = write_csv(tmp_path / "d.csv", ["TIME", "a", "b", "c", "LABEL"], rows)
    record = dict(RECORD)
    record["downloads"] = {"x/d.csv": hashlib.sha256(path.read_bytes()).hexdigest()}
    record["zip_member"] = {"name": "z.csv", "sha256": "0"}
    record["files"] = {
        "dataset03": {"file": "d.csv", "rows": 5, "first": "01/01/20 00", "last": "01/01/20 04"},
        "other": {"file": "d.csv", "rows": 6, "first": "01/01/20 00", "last": "01/01/20 04"},
    }
    record["files"]["dataset03"]["list"] = None
    record["files"]["other"]["list"] = str(tmp_path / "missing.csv")
    results = batadal.run_checks(record, tmp_path)
    outcome = {(what, check): text for what, check, text in results}
    assert outcome[("dataset03", "hash")] == "pass"
    assert outcome[("dataset03", "constant columns")] == "pass"
    assert outcome[("other", "time")].startswith("FAIL: 5 rows, expected 6")
    assert outcome[("other", "list")].startswith("absent")


# download script: a mismatch keeps the earlier copy


def test_download_mismatch_keeps_the_earlier_copy(tmp_path, monkeypatch, capsys):
    import importlib.util

    spec = importlib.util.spec_from_file_location("download", "scripts/download_batadal.py")
    download = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(download)
    monkeypatch.setattr(download, "TARGET", tmp_path)
    (tmp_path / "f.csv").write_bytes(b"earlier")
    with pytest.raises(SystemExit, match="earlier copy kept"):
        download.store("f.csv", b"changed", hashlib.sha256(b"new").hexdigest())
    assert (tmp_path / "f.csv").read_bytes() == b"earlier"
    download.store("f.csv", b"new", hashlib.sha256(b"new").hexdigest())
    assert (tmp_path / "f.csv").read_bytes() == b"new"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["f.csv"]
