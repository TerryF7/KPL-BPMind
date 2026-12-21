# 赛前胜率、锁阵预测与逐手回放

从项目根目录运行。使用本机的 KPL-Dataset v0.3.0 校验缓存和原有 analytics 依赖。整个流程不访问 LLM 服务，不需要前端或 GPU。

## 复算

**首次运行**先生成批次，再校验结果。下方示例不需要预先生成其他实验的答卷。

```bash
uv run --locked --group analytics python -m eval.winrate --workers 4 --samples 512 --draws 2000 --tune
uv run --locked --group analytics python -m eval.winrate.verify
```

**已有批次**可单独回放一轮、生成补充报告或运行测试。

```sh
uv run --locked --group analytics python -m eval.winrate.case --game 1054884368_119_1791536354 --turn 6
uv run --locked --group analytics python -m eval.winrate.review --samples 4096
uv run --locked pytest -q analytics/tests eval/tests/winrate
```

- 默认批次为 `data/verification/winrate-v0.3.0-p7-12-2019`。输出目录已存在时会停止。重跑可加 `--output data/verification/winrate-repeat`，其余命令用 `--batch data/verification/winrate-repeat` 指向新批次。建议将 BLAS 线程数设为 1 再开多进程。
- `--tune` 复现 24 组开发期记忆长度对照。不会用本次复查或年总结果调整主模型。校验工具只读，核对文件、目标局、胜负、指标、逐手禁选和终局概率。已生成[赛事信号基线](../validation/README.md)时，可给 `verify` 追加 `--baseline data/verification/analytics-v0.3.0-all-2019/scores.csv.gz` 做跨批次核对。
- 单轮工具按轮次计数，从 1 开始。可用 `--protocol frozen` 检查已核验战报时间的短窗。上例为年总蓝方一抢完成后的红方双选，同一轮不能偷看第一个人的落位。传 `--candidate 171+312 --candidate 107+171 --candidate 171+519` 可以比较指定的三组候选。名字只查该窗口以前的场次，输出不包含本轮真实动作、后续选择或胜者。
- `review` 在主批次目录中生成补充报告 `checks/report.md`，包含选择分布配对检验、五人组合切片、独立抽样复核与一例年总双选。每个回放窗取第一局可回放比赛，另用种子重抽。抽样稳定性不能验证未发生的干预。复算时可加 `--output 新目录`，不能覆盖已有目录。

## 对比加入 2019 年前后

仅当本地同时保留了加入 2019 年前后的两份批次时运行。以下命令保留原批次，重算工作台按日截断的锁阵概率。每次使用新的输出目录。离线已知首发按周冻结，工作台隐藏首发并按比赛日更新。两批共用后者的原始实力和英雄项，仅切换开发期拟合的校准值。`verify` 使用完整赛历复核当前批次，`compare` 校验两份清单并核对目标标识、系列赛和胜者。2019、2020 只比较未校准的时间外概率，避免将开发集用作独立验证。

```sh
old=data/verification/winrate-v0.3.0-p7-12
out=data/verification/winrate-v0.3.0-p7-12-2019/comparison
uv run --locked --group analytics python -m eval.winrate.verify
mkdir -p "$out"
uv run --locked --group analytics python -m eval.winrate.web_history --output "$out/web.csv"
uv run --locked --group analytics python -m eval.winrate.compare --old "$old" --folder "$out"
```

## 哪些信息可以使用

2019 赛季起，按赛事年度划分，跨年比赛仍归所属赛季。只保留完赛时间可核对的普通局。目标和参考不能共享系列赛。模型拟合截止到第一场目标比赛日的前一天。逐手时可以使用同一系列赛前局已经消耗的英雄。按当场已知的 KPL 身份计算战队、五人及选手参数，含 KPL 在杯赛对其他战队的表现，非 KPL 对手只使用公共水平。英雄热度、分路支持和共现基底覆盖所有战队。

| 窗口 | 数量 | 可用历史与目标 |
|---|---:|---|
| history | 252 | 目标与 recent 一致，允许前 365 天跨届数据。为主检验 |
| recent | 252 | 同届此前最多 21 天，按 7 天滚动 |
| transfer | 31 | 上一届全部完赛后才允许整届迁移，排除日期交叠的 2019 春季赛至世冠选拔赛 |
| frozen | 16 | 2026 年近邻短窗，另核对战报公开时间，沿用 recent 的校准 |

四种方案之间存在相同目标。不同窗口计数不能当作独立小局相加。只有 frozen 另核对公开时间，其余协议依据完赛时间。比赛服构建号缺失时不补猜。当前五人作为已知输入，没有额外核验名单公布时间。目标局的分路、选手和英雄的真实对应关系均隐藏。逐手回放还要确认赛制、前局消耗和同手序证据。

## 验证设计

从赛前实力开始，逐步加入阵容与后续策略。对照结果以同一小局上的预测损失为准。

### 赛前实力（Phase 7）

重建 Phase 6 的固定 Bradley–Terry 与 Elo，另比较每日 Glicko-2 和 14、45、90、135 天半衰期。开发集再比较 180、365、730 天历史范围。采用 365 天、半衰期 135 天和队内选手先验标准差 0.12。相同半衰期和选手先验下，两年方案在所有开发局上的校准 Log Loss 低约 0.00007，本次优先缩短历史跨度。

### 首发阵容（Phase 8）

对照独立选手、整套五人和组合层次。每次按当场五人重算，跨队或跨赛季不继承同名个人记录。阵营、战队、选手的参数用高斯先验收缩，采用 Laplace 近似并对概率积分。只在可核对的组别间比较。上轮 S/A/B 跨组对照是补充分析，未用于选模。

### 英雄信号（Phase 9）

在控制实力后计算长期英雄、短期英雄、BP 热度和最大权匹配熟练度。短期强度限制在 84 天内，半衰期 21 天，跨届权重乘 0.35。热度是参考期内按 21 天半衰期加权的禁选次数对数，不等于原始 BP 率。

### 搭配与对位（Phase 10）

对照同边与对边独立英雄对及六维低秩模型。配对不足时向零收缩，混合使用与胜负关联不能作为因果克制证据。

### 选模与校准（Phase 11）

先用 2019–2022 赛季的时间外预测拟合校准，在 2023–2024 赛季选阵容项。与最小损失相差不超过 0.0002 时优先用项数少的方案。主方案和短窗仅在逐手回放支持的可加项中选择，同时在选模表保留不限制特征时的优胜者。若两者不同，将已知首发的额外模型记录在 `lineup_only`。用全部开发预测重估，先写 `lock.json` 再计算复查与年总。赛前和锁阵共用同一赛前校准项。年总已经参与过其他历史分析，不能当作从未看过的确认集。

### 逐手模拟（Phase 12）

先给前缀估值，再揭示动作。用近期策略支持内条件概率靠前的三个动作作为可比较集合，双选合并次序。双方按历史策略继续到终局。不干预及各候选使用相同的后续随机数，末手可直接枚举。前半模拟选最高者，后半独立估值。不能走完的分支按同一抽样列共同剔除。未知临时禁用、局内临场发挥和沟通策略无法还原。

### 验收条件

主指标为逐小局 Log Loss 差，按系列赛配对重抽。对照方向为方法减基线，负值表示损失下降。复查期至少三届，95% 区间上端低于零，Brier 与按届等权损失均下降，改善届数过半，五箱校准误差不超过 5%，年总两项损失均不升才通过。诊断切片不做二次筛选。主模型未通过时维持离线用途。

## 如何读结果

先看批次目录中的 `report.md`，再根据问题定位细表。

| 文件 | 内容 |
|---|---|
| `development.json`、`evaluation.json` | 每窗起止、参考与目标 ID、可评数量 |
| `development.csv.gz`、`evaluation.csv.gz` | 同一行的原始预测、选手模型的近似参数区间、真实胜者 |
| `tuning.csv`、`selection.csv`、`lock.json` | 开发范围敏感性、候选选择和冻结参数 |
| `predictions.csv.gz`、`metrics.csv`、`gates.json` | 蓝方赛前与锁阵预测、逐项增量和各验收条件 |
| `slices.csv`、`calibration.csv` | 赛事、分组、首发变化和分箱校准样本 |
| `previous_tiers.csv`、`tier_metrics.csv` | 另查上轮分组时的赛前依据和按赛段结果 |
| `replay.json`、`paths.csv`、`stages.csv` | 跳过原因、逐局阶段概率、配对真实损失 |
| `information.csv` | 空 BP 与锁阵的差别，首局与后续局另列 |
| `turns.csv.gz`、`turn_metrics.csv` | 动作、选择概率、模拟候选、分路支持和稳定性 |
| `manifest.json` | 发布件、运行环境和文件 SHA-256 |

`side` 的 0 为蓝方、1 为红方。`pre`、`before`、`after`、`post` 和 `action_values` 为蓝方概率。`actions` 用竖线分隔备选，双选内用加号连接。`selected` 和 `repeat` 在 CSV 从 0 开始，在单轮工具输出从 1 开始。`policy`、`forced` 和 `gain` 为执行方视角的后半样本自然策略、指定选择和差值。`mc_se` 仅描述模拟误差。

`covered` 指实际动作在完整策略支持内，不要求位于三个展示候选内。`relaxed` 表示已揭示英雄不能在历史分路中完成分配，该前缀作了放宽。未见英雄、空禁、无效禁用和不受支持的实际选择均保留在动作 Brier 分母。`stable` 比较独立两半样本，`consistent` 比较两个后续策略，`same_scorer` 比较只用长期英雄胜负和只用热度的首选。这些量都不等于真实推荐胜率，也不用于给 LLM 打分。
