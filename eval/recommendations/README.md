# 推荐质量与答卷

**复现一抢 Recall@5** 用完整排序。**比较时间衰减** 用同轮偏好对照。两者都按年总首日冻结历史，在同一批 238 局上运行，无需模型连接。

```sh
uv run --locked python -m eval.recommendations.strategy
uv run --locked python -m eval.recommendations.annual
```

| 命令 | 排序依据 | 一抢 Recall@5 ↑ |
|---|---|---:|
| `strategy` | 应用的完整排序 | 202/238 |
| `annual` | 同轮偏好，历史等权 | 203/238 |
| `annual` | 同轮偏好，90 天半衰期 | 204/238 |

结果中的 `hit5` 是命中次数。分母取全部题数 `tests`，包括无方案和英雄库未覆盖的局面。只有后两行可以直接比较时间衰减的影响。其他答卷实验使用[近邻短窗](../datasets/README.md)。所有命令从仓库根目录运行。

## 用已有答卷复算

执行 `uv run --locked python -m eval --split finals --pick 批次名`，默认从 `data/assessment/` 读取 `responses-批次名.json`。用 `--answers-dir` 指定其他目录。可按需提供与当前题目匹配的 `--pick`、`--double`、`--ban`、`--reserve`、`--evidence`、`--ban-probabilities` 批次。

- `--double` 读取单个批次。第 18–19 手一题只调用一次，要求返回同一组两人，再独立检查五路可行性。`--ban` 评分模拟末禁，`--ban-probabilities` 核对真实禁用的条件概率。
- 题目、提示或批次不匹配，或有未作答的请求时停止复算。已记录的失败仍在分母中，补齐等任务全题计零，条件概率回退到基础概率。有效题只与同一子集上的规则比较。
- 通常按系列赛重抽 95% 区间。同日独立配对每场只出题或只复核，按场对重抽。多次复算相同的总决赛不会增加独立样本量。

## 分阶段推荐

`strategy` 用已知全局消耗和真实禁选前缀复算首轮禁用、蓝方一抢和二轮禁用。双选整轮加入前缀，隐藏当局最终分路。各阶段分别输出总题数、目标在赛前英雄库中的次数、有方案次数和前五命中次数。

`second_ban` 独立核对二轮禁用。枚举对方已选英雄一人一路的排法，取赛前各分路出场次数乘积最大者。并列时仅将所有最优排法都占用的分路视作已占。`occupied` 统计推荐落在已占分路的次数，`first_occupied` 单看首位，`unverified` 单列无法还原分路的局面。

## 本手证据 A/B/C 对照

`uv run --locked python -m eval.recommendations.choice --split development` 默认离线运行。可替换为 `replication` 或 `finals`。核对冻结摘要和公开战报，对每个真实红方末选独立复算候选分数。双选内部仅按 ID 排序。实际末选不在参考候选池的局仍留在分母。前三名命中衡量历史选择一致性。

A 仅传基础局面，B 增加原有近期关系，C 再加职业偏好。三组使用同一参考日历和模型。模拟末选、换位与整组双选分别评分，历史末选另计 Recall@3（`historical_hit3` 各组计数除以历史末选总数）。一抢和末选每题仅有一个真实目标，此时 Recall@K 等于 Hit Rate@K。多目标任务须先定义目标集合，整组匹配另计。答卷只保存状态、候选 ID、耗时、Token 和证据是否可用。缺失 Token 不补零。新提示和双选协议使用新指纹，旧批次需在原版本复算。

指定 `--run 批次名` 复算三组已有答卷。只有明确获准调用服务后才另加 `--live`，用 `--limit N` 控制所有组本次新增请求合计。每个批次先完成 A，再采集 B、C。双选两人同时生成。未产生真实模型答卷前，不能将离线统计模型的结果当作 Agent 效果。

## 采集与检查

```bash
uv run --locked python -m eval.collect pick --split development
uv run --locked python -m eval.audit --include-replication
```

第一条只预览末选题数。改用 `double` 可预览双选，每局一题。采集入口的任务名与上面的六个批次参数一致，去掉开头的 `--`。确需新答卷时同时加 `--live --run 批次名`，这会调用本机配置的模型，可能产生费用。`--limit N` 限制本次新增请求数，双选每组一次。同一批次只补未尝试的题，保留已记录的失败。

审计覆盖全部 16 个窗口，共 32 份摘要。若摘要改变，应先核对发生变化的比赛与字段。

研究记录见[历史实验结果](../../docs/bp-experiments.md)。当前发布库的指标以本地重新生成的报告为准。
