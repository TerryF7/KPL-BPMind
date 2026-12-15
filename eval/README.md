# KPL 离线评估

从项目根目录运行 `uv run --locked python -m eval --split finals`，在终端查看年度总决赛留出集报告。没有指定答卷时只计算离线对照，模型成绩显示为「—」。

## 按主题查找实验

| 要回答的问题 | 命令（接在 `uv run --locked python -m` 后） | 方法和证据 |
|---|---|---|
| 样本、分组、手序和公开时间是否可核对 | `eval.audit --include-replication` | [数据划分与审计](datasets/README.md) |
| 阵容能否分路，全局消耗如何影响禁选 | `eval --split finals` | [BP 质量与规则对照](bp/README.md) |
| 推荐能否补位，是否响应局面变化 | `eval.collect pick --split finals` 预览题量 | [出题、答卷与评分](recommendations/README.md) |
| 额外的职业偏好信息能否改变推荐 | `eval.recommendations.choice --split finals` | [A/B/C 对照](recommendations/README.md#本手证据-abc-对照) |

年总短窗包含 8 场 35 局。职业选择的一致性与推荐的可执行性分别评分。

## 结果与复现

- `data/assessment/` 存放本地答卷，历史记录见[历次实验](results.md)。
- 数据版本由 `kpl_core.dataset` 锁定。优先使用校验通过的缓存，缺失时可能下载数据集。可用 `KPL_DATASET_PATH` 指向同版本本地 SQLite。
- 答卷采集默认只预览。只有显式传入 `--live` 并指定批次时才调用模型，可能产生费用。详见[采集说明](recommendations/README.md)。
- [共享工具](shared/)处理文件和按系列赛重抽。原有短窗报告和赛事模型沿用各自的抽样方法和种子。测试按主题放在 [tests/](tests/)。 用 `uv run --locked pytest -q eval/tests` 单独运行。
