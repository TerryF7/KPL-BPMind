"""共享输出不覆盖已冻结的结果，压缩和普通文件按同一方式读回。"""

import gzip

import pytest

from eval.shared.files import csv_rows, dump, write_csv


def test_streaming_csv_round_trip(tmp_path):
    rows = [dict(hero="盾山", note="第一行\n第二行"), dict(hero="艾琳", note="a,b")]
    table = tmp_path / "stats.csv"
    compressed = tmp_path / "stats.csv.gz"
    write_csv(table, iter(rows))
    with gzip.open(compressed, "wb") as out:
        out.write(table.read_bytes())
    assert list(csv_rows(table)) == list(csv_rows(compressed)) == rows


def test_missing_rows_do_not_leave_an_empty_output(tmp_path):
    path = tmp_path / "stats.csv"
    with pytest.raises(ValueError, match="没有可写入"):
        write_csv(path, iter(()))
    assert not path.exists()


def test_existing_outputs_are_immutable(tmp_path):
    path = tmp_path / "prior"
    path.write_bytes(b"locked")
    for writer, data in ((write_csv, [{"x": 2}]), (dump, {"x": 2})):
        with pytest.raises(FileExistsError):
            writer(path, data)
        assert path.read_bytes() == b"locked"
