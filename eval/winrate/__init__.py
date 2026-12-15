"""Phase 7–12 时间外验证。禁止读取整届复盘库或由目标胜负构成的统计。"""

from pathlib import Path

from kpl_core.dataset import VERSION

DEFAULT = Path("data/verification") / f"winrate-v{VERSION}-p7-12-2019"
