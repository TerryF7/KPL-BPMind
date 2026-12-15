# 推荐质量与答卷

[出题](scenarios.py)、[答卷存取](responses.py)和[评分](scorecard.py)共用[同一批短窗](../datasets/README.md)。以下命令均从项目根目录运行。

## 用已有答卷复算

执行 `uv run --locked python -m eval --split finals --pick 批次名`，默认从 `data/assessment/` 读取 `responses-批次名.json`。用 `--answers-dir` 指定其他目录。可按需提供与当前题目匹配的 `--pick`、`--double`、`--ban`、`--reserve`、`--evidence`、`--ban-probabilities` 批次。

- `--double` 自动读取 `-18` 与实际需要的 `-19` 两批。首选无法衔接时不会虚构第二手。`--ban` 评分模拟末禁，`--ban-probabilities` 核对真实禁用的条件概率。
- 题目、提示或批次不匹配，或有未作答的请求时停止复算。已记录的失败仍在分母中，补齐等任务全题计零，条件概率回退到基础概率。有效题只与同一子集上的规则比较。
- 通常按系列赛重抽 95% 区间。同日独立配对每场只出题或只复核，按场对重抽。多次复算相同的总决赛不会增加独立样本量。

## 本手证据 A/B/C 对照

`uv run --locked python -m eval.recommendations.choice --split development` 默认离线运行。可替换为 `replication` 或 `finals`。核对冻结摘要和公开战报，对每个真实红方末选独立复算候选分数。双选内部仅按 ID 排序。实际末选不在参考候选池的局仍留在分母。前三名命中衡量历史选择一致性。

A 仅传基础局面，B 增加原有近期关系，C 再加职业偏好。三组使用同一参考日历和模型。模拟末选、换位、双选沿用原有评分，历史末选另计 Hit@3。答卷只保存状态、候选 ID、耗时、Token 和证据是否可用。缺失 Token 不补零。旧实验的证据限制和答卷指纹不变。

指定 `--run 批次名` 复算三组已有答卷。只有明确获准调用服务后才另加 `--live`，用 `--limit N` 控制所有组本次新增请求合计。每个批次先完成 A，再采集 B、C。第二手由各组实际首选生成。未产生真实模型答卷前，不能将离线统计模型的结果当作 Agent 效果。

## 采集与检查

```bash
uv run --locked python -m eval.collect pick --split development
uv run --locked python -m eval.audit --include-replication
uv run --locked pytest -q eval/tests
```

第一条只查看计划题数，双选只统计首手。[采集入口](../collect.py)的任务名与上面的六个批次参数一致，去掉开头的 `--`。确需新答卷时同时加 `--live --run 批次名`，这会调用本机配置的模型，可能产生费用。`--limit N` 限制本次新增请求数，双选两手合计。同一批次只补未尝试的题，保留已记录的失败。审计覆盖全部 16 个窗口，共 32 份摘要。若摘要改变，应先核对发生变化的比赛与字段。

研究记录见[历史实验结果](../results.md)。当前发布库的指标以本地重新生成的报告为准。
