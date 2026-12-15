"""一次重放 Phase 7–12。全部校验通过后发布本地批次，不改写已有结果。"""

import argparse
import platform
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import scipy

from analytics.models.strength import PLAYERS
from kpl_core.dataset import SHA256, VERSION, connect, digest

from . import DEFAULT, divisions, metrics, replay, select, turn_metrics
from ..datasets.windows import evaluation_events
from ..shared.files import dump, write_csv
from .records import collect
from .report import render
from .schedule import schedule
from .tune import sensitivity


def build(output, workers=2, draws=2000, samples=512, tune=False):
    if output.exists():
        raise FileExistsError(f"输出目录已存在，请另选 --output {output}")
    if workers < 1 or draws < 1 or samples < 4 or samples % 2:
        raise ValueError("无效进程数、重抽次数或模拟次数")
    windows = schedule()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        batch = Path(temp) / "batch"
        batch.mkdir()
        if tune:
            from contextlib import closing
            with closing(connect()) as db:
                all_games = (g for event in evaluation_events(db) for g in event.games)
                write_csv(batch / "tuning.csv", sensitivity(windows, all_games))
        collect(windows, batch, development=True)
        select.lock(batch)
        collect(windows, batch, development=False)
        print("Phase 11", metrics.summarize(batch, draws), flush=True)
        replay.run(batch, windows, samples, workers)
        turn_metrics.summarize_turns(batch, draws)
        divisions.audit(batch, draws, windows)
        render(batch)
        dump(batch / "manifest.json", dict(
            version=VERSION, sha256=SHA256, windows=len(windows), prior=asdict(PLAYERS),
            draws=draws, samples=samples, python=platform.python_version(),
            numpy=np.__version__, scipy=scipy.__version__,
            files={f.name: digest(f) for f in sorted(batch.iterdir()) if f.is_file()},
        ))
        if output.exists():
            raise FileExistsError(output)
        batch.rename(output)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--samples", type=int, default=512)
    parser.add_argument("--draws", type=int, default=2000)
    parser.add_argument("--tune", action="store_true", help="另复算 24 组仅开发集记忆长度对照")
    args = parser.parse_args()
    print(build(**vars(args)))


if __name__ == "__main__":
    main()
