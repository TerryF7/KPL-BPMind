# 推荐质量与答卷

出题、答卷存取和评分共用[同一批短窗](../datasets/README.md)。以下命令均从项目根目录运行。

## 用已有答卷复算

执行 `uv run --locked python -m eval --split finals --pick 批次名`，默认从 `data/assessment/` 读取 `responses-批次名.json`。用 `--answers-dir` 指定其他目录。可按需提供与当前题目匹配的 `--pick`、`--double`、`--ban`、`--reserve`、`--evidence`、`--ban-probabilities` 批次。

- `--double` 读取单个批次。第 18–19 手一题只调用一次，要求返回同一组两人，再独立检查五路可行性。`--ban` 评分模拟末禁，`--ban-probabilities` 核对真实禁用的条件概率。
- 题目、提示或批次不匹配，或有未作答的请求时停止复算。已记录的失败仍在分母中，补齐等任务全题计零，条件概率回退到基础概率。有效题只与同一子集上的规则比较。
- 通常按系列赛重抽 95% 区间。同日独立配对每场只出题或只复核，按场对重抽。多次复算相同的总决赛不会增加独立样本量。

## 滚动窗口职业选择对照

运行 `uv run --locked python -m eval.recommendations.annual`。以年总首日为截止日，固定自适应窗口的参考局、分路、机会和先验算法，只比较等权与 90 天半衰期。以每局蓝方一抢前的可见池核对 Recall@5。输出中的 `hit5` 为召回次数，除以 `tests` 才是 Recall@5，不能除以候选覆盖数 `covered`。该指标只评估职业偏好排序，不衡量模型表现和胜率。

### 分阶段推荐

运行 `uv run --locked python -m eval.recommendations.strategy`，无需模型。冻结 2026 年度总决赛开赛前的英雄、比赛分路和历史统计，用已知全局消耗的真实禁选前缀复算首轮禁用、蓝方一抢和二轮禁用。双选整轮加入前缀，不使用当局最终分路。输出各阶段题数、实际目标在赛前英雄库中的次数、有方案次数和前五召回次数。分母保留库中未见英雄和无方案的题。该对照衡量本地候选与历史禁选的一致性，不评估模型解释或实战胜率。

`second_ban` 独立核对二轮禁用。枚举对方已选英雄一人一路的排法，取赛前各分路出场次数乘积最大者。并列时仅将所有最优排法都占用的分路视作已占。`occupied` 统计推荐落在已占分路的次数，`first_occupied` 单看首位，`unverified` 单列无法还原分路的局面。

## 本手证据 A/B/C 对照

`uv run --locked python -m eval.recommendations.choice --split development` 默认离线运行。可替换为 `replication` 或 `finals`。核对冻结摘要和公开战报，对每个真实红方末选独立复算候选分数。双选内部仅按 ID 排序。实际末选不在参考候选池的局仍留在分母。前三名命中衡量历史选择一致性。

A 仅传基础局面，B 增加原有近期关系，C 再加职业偏好。三组使用同一参考日历和模型。模拟末选、换位与整组双选分别评分，历史末选另计 Recall@3（`historical_hit3` 各组计数除以历史末选总数）。一抢和末选每题仅有一个真实目标，此时 Recall@K 等于 Hit Rate@K。多目标任务须先定义目标集合，整组匹配另计。答卷只保存状态、候选 ID、耗时、Token 和证据是否可用。缺失 Token 不补零。新提示和双选协议使用新指纹，旧批次需在原版本复算。

指定 `--run 批次名` 复算三组已有答卷。只有明确获准调用服务后才另加 `--live`，用 `--limit N` 控制所有组本次新增请求合计。每个批次先完成 A，再采集 B、C。双选两人同时生成。未产生真实模型答卷前，不能将离线统计模型的结果当作 Agent 效果。

## 采集与检查

```bash
uv run --locked python -m eval.collect pick --split development
uv run --locked python -m eval.audit --include-replication
uv run --locked pytest -q eval/tests
```

第一条只查看计划题数，双选每局一题。采集入口的任务名与上面的六个批次参数一致，去掉开头的 `--`。确需新答卷时同时加 `--live --run 批次名`，这会调用本机配置的模型，可能产生费用。`--limit N` 限制本次新增请求数，双选每组一次。同一批次只补未尝试的题，保留已记录的失败。审计覆盖全部 16 个窗口，共 32 份摘要。若摘要改变，应先核对发生变化的比赛与字段。

研究记录见[历史实验结果](../../docs/bp-experiments.md)。当前发布库的指标以本地重新生成的报告为准。
