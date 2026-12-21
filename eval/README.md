# KPL 离线评估

从项目根目录运行。最常用的两个命令分别用于看年度总决赛的 BP 报告和核对已有胜率批次。

```bash
uv run --locked python -m eval --split finals
uv run --locked --group analytics python -m eval.winrate.verify
```

第一条在终端输出 Markdown。没有指定答卷时只计算离线对照，模型成绩显示为「—」。第二条只读已有结果，首次生成请看下表的「模型与回放」。两条命令均不请求模型。

## 按主题查找实验

| 要回答的问题 | 命令（接在 `uv run --locked python -m` 后） | 方法和证据 |
|---|---|---|
| 样本、分组、手序和公开时间是否可核对 | `eval.audit --include-replication` | [数据划分与审计](datasets/README.md) |
| 阵容能否分路，全局消耗如何影响禁选 | `eval --split finals` | [BP 质量与规则对照](bp/README.md) |
| BP 咨询是否识别完整意图、按需授权并正确引用证据 | `eval.agent` 预览题量与请求上限 | [Agent 评估](agent/README.md) · [混合问题与跨届评估](agent/benchmark/README.md) |
| 逐手评审能否交付两方意见，分歧有何依据 | `eval.agent.pairs --all-turns` 预览同题对照 | [分阶段实测与复算](agent/README.md#逐手评审) |
| 自然问法、跨届局面、限时交付与重复运行 | `eval.agent --suite diverse`、`eval.agent.stability` | [扩展样本与复测](agent/README.md#扩展样本与复测) |
| 推荐能否补位，是否响应局面变化 | `eval.collect pick --split finals` 预览题量 | [出题、答卷与评分](recommendations/README.md) |
| 额外的职业偏好信息能否改变推荐 | `eval.recommendations.choice --split finals` | [A/B/C 对照](recommendations/README.md#本手证据-abc-对照) |
| 英雄、战队和选手信号能否跨赛事复现 | `eval.validation` | [Phase 6 赛事模型基线](validation/README.md) |
| 赛前和锁阵概率有多准，逐手推荐有多稳定 | `eval.winrate` | [Phase 7–12 模型与回放](winrate/README.md) |

**先看样本范围。** `eval --split finals` 对应年总短窗 8 场 35 局。胜率主检验在同届按周滚动，年总有 36 场 169 局。不同时间方案会覆盖相同比赛，不能相加。职业选择的一致性、推荐的可执行性和胜负预测分别评分。模拟分差无法证明换英雄带来的真实胜率收益。

## 结果与复现

- 生成 v0.3.0 批次的主报告 `report.md` 和补充复核 `checks/report.md`。重算用新输出目录。`data/verification/` 保留原始批次，`data/assessment/` 存放本地答卷，历史记录见[历次实验](../docs/bp-experiments.md)。
- 数据版本由 `kpl_core.dataset` 锁定。优先使用校验通过的缓存，缺失时可能下载数据集。可用 `KPL_DATASET_PATH` 指向同版本本地 SQLite。
- 答卷采集默认只预览。只有显式传入 `--live` 并指定批次时才调用模型，可能产生费用。
- BP 咨询用 `eval.agent --mock --run baseline` 运行模拟回归，真实采集还需另行授权和累计预算 `--max-calls`。合成验收、整届复盘和年总受限回放分别统计。复盘和回放直接校验本地发布库缓存。
- `shared/` 负责文件读写和按系列赛重抽。原有短窗报告和赛事模型沿用各自的抽样方法和种子。测试按主题放在 `tests/`。

## 运行全部评估测试

首次运行先校验赛事库并生成供 Agent 复盘使用的全量统计。已有兼容的全量报告时可跳过第二条命令。

```bash
python3 scripts/check_kpl.py
uv run --locked --group analytics python -m analytics --draws 0
uv run --locked pytest -q eval/tests
```
