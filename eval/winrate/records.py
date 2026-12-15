"""逐窗预测。每个模型在同一行上留下概率，校准与评估可在不重训的情况下复算。"""

import csv
import gzip
import json
from io import TextIOWrapper

from kpl_core.dataset import SHA256, VERSION, digest

from ..shared.files import csv_rows, dump
from .scoring import score


def collect(windows, batch, development):
    name = "development" if development else "evaluation"
    if not development:
        locked = json.loads((batch / "lock.json").read_text())
        if (locked["sha256"] != SHA256 or locked["fit_sha256"] !=
                digest(batch / "development.csv.gz")):
            raise ValueError("训练分数与锁定文件不匹配")
        last = max(m["through"] for m in locked["methods"].values())
        if any(g.day <= last for w in windows if w.league[:4] > "2024" for g in w.target):
            raise ValueError("校准与后续评估时间交叠")
    writer = None
    manifest = []
    with gzip.GzipFile(batch / f"{name}.csv.gz", "xb", mtime=0) as archive, TextIOWrapper(
            archive, encoding="utf-8", newline="") as out:
        for w in windows:
            if (w.league[:4] <= "2024") != development:
                continue
            rows = list(score(w))
            manifest.append({**w.manifest(), "scored": len(rows)})
            if rows and writer is None:
                writer = csv.DictWriter(out, fieldnames=list(rows[0]))
                writer.writeheader()
            if rows:
                writer.writerows(rows)
            if len(manifest) % 50 == 0:
                print(name, len(manifest), w.key, flush=True)
    dump(batch / f"{name}.json", dict(version=VERSION, sha256=SHA256, windows=manifest))


def read(path):
    for row in csv_rows(path):
        yield {k: (v if k in {"protocol", "split", "window", "league", "game", "match", "day", "group", "field"}
                   else int(v) if k in {"outcome", "number", "new_five"} else float(v))
               for k, v in row.items()}
