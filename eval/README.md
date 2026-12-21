# KPL 离线评估

先选要验证的问题。**回答通过核验、命中历史选择、预测实际胜负**分别计分，三者不能互相替代。以下命令从仓库根目录运行，使用 Python 3.12 和 uv，无需模型密钥。

## 复现首页的 BP 指标

```sh
# 年总一抢，查看「蓝方一抢」下的 hit5 和 tests
uv run --locked python -m eval.recommendations.strategy

# 年总双选，查看「年总全部」的首组和前三命中数
uv run --locked python -m eval.agent.pairs.ranking

# 三届第 18 手，查看「合计」的前三命中与共用一人
uv run --locked python -m eval.agent.pairs.late
```

| 要核对的结果 | 样本与计算 |
|---|---|
| 一抢 Recall@5 | 202/238。使用完整的本手排序 |
| 双选 Recall@1、Recall@3 | 95/714、184/714。238 局各取第 6、8、18 手，整组匹配 |
| 第 18 手 Recall@3 | 94/766。2025 春季赛、2025 和 2026 挑战者杯合计 |
| 三组共用一人 | 99/746。仅计算给足三组的窗口，检查是否有一名英雄出现在全部三组中 |

### 为什么同一届赛事有不同的局数

2026 年 KPL 年度总决赛（`20260004`）按任务划分样本。下列范围有重叠，不能相加。

| 目标样本 | 任务 | 参考信息 |
|---|---|---|
| 238 个普通局 | 一抢与双选历史回放 | 开赛前冻结统计，每手只揭示此前动作 |
| 169 局，36 场系列赛 | 胜率主检验 | 按周滚动，用目标周以前的历史 |
| 35 局，8 场系列赛 | 短窗 BP 评估 | 擂台赛 10 月 6–9 日作参考，10 月 10–14 日作目标 |
| 80 个局面 | 五模型逐手评审 | 每手 4 题，含 68 个真实窗口与 12 个模拟补位 |

## 按主题查找实验

| 你想验证什么 | 方法与入口 |
|---|---|
| 样本、时间和手序是否可核对 | [数据划分与审计](datasets/README.md) |
| 阵容能否分路，全局消耗如何影响禁选 | [BP 质量与规则对照](bp/README.md) |
| 推荐能否补位、响应换位，使用了哪些依据 | [推荐质量与答卷](recommendations/README.md) |
| 问答能否正确调用工具、引用证据并处理追问 | [Agent 评估](agent/README.md) · [规划器消融](agent/benchmark/README.md) |
| 评审能否按时交付两份意见 | [逐手评审](agent/README.md#逐手评审) · [真实模型结果](../docs/agent-models.md) |
| 战队、选手和英雄信号能否跨赛事复现 | [赛事信号验证](validation/README.md) |
| 赛前和锁阵概率有多准，逐手模拟有多稳定 | [胜率与回放](winrate/README.md) |
| 早期对照检验过哪些假设 | [57 轮历史实验](../docs/bp-experiments.md) |

## 运行全部评估测试

先校验赛事库，再生成 Agent 复盘所需的全量统计。已有兼容的全量报告时跳过第二条命令。默认目录不会覆盖已有结果。

```sh
python3 scripts/check_kpl.py
uv run --locked --group analytics python -m analytics --draws 0
uv run --locked pytest -q eval/tests
```

- **数据**　优先复用校验通过的 v0.3.0 缓存。应用下载失败时可读取 `KPL_DATASET_PATH`。Agent 复盘与回放直接检查 `.cache/kpl-dataset/kpl-data.sqlite3`，需确保该路径下有同版本普通文件。
- **答卷**　推荐批次默认保存在 `data/assessment/`，Agent 与模型验证批次在 `data/verification/`。复算传入原批次，重测用新名称。中断和失败留在分母。
- **模型调用**　采集入口默认预览。`--mock` 使用模拟响应。只有明确指定 `--live` 才会请求已配置的模型，可能产生费用。Agent 真实采集还需要批次名和累计请求上限。
