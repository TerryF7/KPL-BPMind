# BP 咨询 Agent 评估

从教练发起问题到最终回答，分别核对意图、权限、工具、证据和多轮上下文。主套件用于稳定回归和限额采集，[扩展实验](benchmark/README.md)专测混合意图、跨届依赖和失败恢复。推荐排序、历史选择一致性和胜率预测仍由[各自的评估](../README.md#按主题查找实验)负责。

[五模型实测](../../docs/agent-models.md)比较问答、单 Agent、双 Agent 和自适应评审的完成率、用量与延迟。

## 运行

在项目根目录用 Python 3.12 和 uv 运行。评估代码、题库和测试随仓库提供，答卷、脱敏轨迹和生成的报告保留在本地。使用现有 LangChain、Pydantic、httpx 和 pytest，无需另建评估服务。

```bash
# 无数据时先单独预览合成题
uv run --locked python -m eval.agent --suite synthetic
# 预览全部题组、轮数和预计请求上限
uv run --locked python -m eval.agent
# 只模拟模型，实际执行咨询和工具。新实验请换批次名
uv run --locked python -m eval.agent --mock --run baseline
# 复算完整批次。单独传 --run 永远不会补发请求
uv run --locked python -m eval.agent --run baseline
# 在待测版本上用同样的题组生成 candidate，再按题号及轮次配对
uv run --locked python -m eval.agent --mock --run candidate
uv run --locked python -m eval.agent --compare baseline candidate
uv run --locked pytest -q eval/tests/agent
```

**本地数据。** 合成题不依赖赛事库。复盘和回放即使只预览或复算，也直接校验 `.cache/kpl-dataset/kpl-data.sqlite3`，须事先放好与 KPL-Dataset v0.3.0 大小和 SHA-256 匹配的普通文件。仅设置 `KPL_DATASET_PATH` 不能替代这里的缓存。复盘另需 [analytics](../../analytics/README.md) 默认目录中兼容的全量报告 `events.sqlite3`，可用 `uv run --locked --group analytics python -m analytics` 生成。单届报告或网页快照不作标准答案。完整离线运行前先准备好依赖和数据。

**真实模型需另行授权。** 只有显式指定 `--live` 才读取本机已保存的模型连接，并将题目、局面和所需证据发送给供应商，可能产生费用。以下仅为获准后的命令示例。

```bash
uv run --locked python -m eval.agent --live --suite review --run v1 --max-calls 50
```

- 预览或采集可选 `--suite synthetic|review|replay|all`，默认 `all`。批次名限 1～80 个英文字母、数字、下划线和连字符。真实采集必须指定批次和正数累计请求上限。主套件当前最多 102 次，分组见下表。上限不等于消费金额。
- 主套件和双选批次均可在 `--run` 时加 `--check`。未采完、检查失败或双选角色缺失会以非零状态退出。已完成批次先写报告，故障注入按预期行为验收。持续集成只跑本地模拟和复算。
- 报告只使用接口返回的用量数值，缓存输入已计入输入，推理已计入输出。缺项和零分开处理。主套件按同一轮中所有请求均有该分项的轮次统计，双选按角色分别记录请求耗时、用量及覆盖数。
- 每次实际发送前扣一次额度，含回填工具结果、超时和上游报错。SDK 自动重试与重定向关闭。本地、直答、Agent 或单届复盘、复盘加本手建议每轮分别预留 0、1、2、3 次。余额不足以开始下一整题时停止，不跳题，不生成不完整报告。
- 用原采集命令续跑。需要增加真实累计额度时先取得相应授权。批次目录加锁，先将整题登记为中断，再原子替换成实际结果。中断按该题上限占用预算，失败和中断均保留在分母中，只补未尝试的题。要重测失败题请建新批次。
- 清单保存时间、Git 版本、工作区源码与锁文件摘要、模型、供应商和端点摘要、提示、题库、数据、`BPMIND_CHOICE` 开关与预算。续跑要保持代码、配置、模型和题库等一致。离线复算使用当前评分器，校验数据与题库指纹、逐行摘要、题号和轮次，原有报告不一致时拒绝覆盖。比较要求两批完整且题库、数据和调用模式相同，每项只对双方都有观测的轮次配对。

## 逐手评审

`eval.agent.pairs --all-turns` 覆盖普通局所有禁选。2026 年总按首日 2026-10-02 冻结图鉴、分路和统计，逐手轮换抽样，每题来自不同小局。题数与起点均为 20 的倍数。第 7、9、19 手用本地推荐首组的第一人模拟刚确认的选人，不读实际连选结果。后续真实窗口恢复赛场历史。

```sh
# 核对全部窗口，包括没有适配候选的局面
uv run --locked python -m eval.agent.pairs.stages
# 预览、离线演练、复核执行者和交手引用
uv run --locked python -m eval.agent.pairs --all-turns --size 80
uv run --locked python -m eval.agent.pairs --all-turns --mock --run turns-a --size 80 --check
uv run --locked python -m eval.agent.pairs.alignment --run turns-a --check
# 只重跑上述样本里的 40 道禁用题，保留原题号
uv run --locked python -m eval.agent.pairs --all-turns --ban-only --mock --run bans-b --size 80 --check
uv run --locked python -m eval.agent.pairs --compare turns-a bans-b --ban-only --arm dual
uv run --locked python -m eval.agent.pairs --run turns-a --with-bans bans-b
```

真实采集须经授权，将 `--mock` 换成 `--live --max-calls N` 并用新批次名。单、双 Agent 总输出上限均为 4,000 Token，按一题三次请求计算，80 题最多 240 次，40 道禁用题最多 120 次。自适应在调用前冻结选择，复用同题对应结果，不额外请求。分流与应用一致，比较已知争抢人数、双方分路出场最高项和红方末选空间。即使模型交付失败也不切组。

报告分列真实窗口、模拟补位和各手次。耗时从建立会话计至核验完成，不含构造候选。`--with-bans` 核对题面、模型、端点摘要、预算、分流和数据版本后，将禁用复测与原选人结果合并到独立报告。保留两份原始答卷。完整交付、分歧和引用匹配都不能衡量战术优劣。

## 双选评审离线对照

本地已有锁定版本的赛事 SQLite 时，运行 `uv run --locked python -m eval.agent.pair_review`。年总 20260004 按首日 2026-10-02 冻结图鉴和分路，用 238 局第 6、8、18 手之前的真实前缀出题。无方案也计入分母。既有年总短窗模拟双选题单列。

A 取本地首组，B 单次请求评审两个视角，C 各请求一次，每次上限 2,000 token。C_equal 将每次上限降到 1,000，与 B 总额度相同。B_equal 将单次上限提高到 4,000，与 C 两路合计的上限相同，便于比较服务端默认推理下的单、双评审。脚本让阵容角色取首组，对手角色优先取有争抢点的首组，核对候选合法性、分路、争抢点、红方末选空间和引用。B、C、C_equal、B_equal 的同角色结果应完全一致。

旧版双选对照的 `adaptive` 仅比较已知争抢人数和红方末选主分路可补位人数。任一指标存在不同的已知值时复用 C，否则复用 B。未知不按零计，模型失败不切组。逐手评估另按上面的应用策略执行。比较推理强度时，保持同一提示、角色、输出上限和验证器，对 gpt-6-luna 分别使用 `run_review(..., effort="low")` 和 `effort=None`（省略推理参数）。

输出按组统计交付、请求、分歧和逐题去重引用，`extra_refs_vs_B` 统计双请求比单请求多引用的证据条数。P50/P95 含公共准备和本地模拟调用。脚本仅验证协作流程，无法衡量真实模型判断、网络延迟或费用。

`uv run --locked python -m eval.agent.pairs.challenges` 在每个合法候选上生成合成正反例，逐项替换引用、分路、预判对象或选人阶段。对照意见须通过，反例须命中对应原因，任一不符即失败。合成意见不代表真实模型错误率。年总真实前缀和短窗模拟前缀分别报告，无模型调用。

同题复核时，完整交付要求两个角色均通过。关键依据齐全要求阵容引用本组补位、对手引用本组争抢，第 18 手另引红方末选空间。新版把关键依据列入交付门槛，跨版本比较时按同一标准复算旧版引用。分歧只计两方完整交付且选择不同组合的题，不代表推荐更优。单请求截断可能同时损失两条意见，诊断时区分请求数与缺失意见数。真实模型对照应记录推理强度、总 Token、含失败开销的每份完整评审用量，以及两版均交付题目的耗时。追加本地校验时单列回放结果。

### 双选实测与离线复算

`eval.agent.pairs` 复用主套件的批次锁、源码指纹、原子保存和传输计数。默认只预览。单 Agent 一次 4,000，双 Agent 并行两次各 2,000，共用同一总输出上限。推理设置与应用一致，详见[评审配置](../../docs/architecture.md#逐手评审)。批次记录推理设置 `effort` 和是否使用预设短语 `menu`。采集时核对请求中的 `reasoning.effort`，配置不同不能续跑或合并。旧批次按原始设置复算。千问的 `qwen4-max` 由模型选择候选、分路、引用和预设战术短语，完整交付率只衡量程序验收结果。真实用量还包括输入。双选双方从同一题面出发，对手与阵容各看自己的依据。单请求同时读取两种依据。

```sh
uv run --locked python -m eval.agent.pairs --size 30
uv run --locked python -m eval.agent.pairs --mock --run pairs-a --size 30
uv run --locked python -m eval.agent.pairs --run pairs-a
uv run --locked python -m eval.agent.pairs.alignment --run pairs-a --check
# 经授权后使用真实接口。每个批次只需运行相应命令
uv run --locked python -m eval.agent.pairs --live --run pairs-b --size 30 --max-calls 90
uv run --locked python -m eval.agent.pairs --live --run pairs-c --size 30 --max-calls 90
uv run --locked python -m eval.agent.pairs --compare pairs-b pairs-c --arm dual
```

- 固定种子 20261216 打乱年总普通局，逐题轮换第 6、8、18 手，每局只取一个有候选的窗口。`--offset 30` 从第 31 题开始，不复用前 30 个入选小局。全量空窗率仍看上面的 714 窗口评估。
- 采集可用 `--arm single` 或 `--arm dual` 只跑一组。gpt-6-luna 的 `--live --low-effort` 只在对照批次切换推理强度。切换设置须新建批次。每批同题先后顺序交替，最多并行三题。整题预留，余额不足时停在题间。中断保留已完成的结果，已认领而未完成的组按上限占用，不重试。模型接口异常会停止认领新题。用相同批次与配置续跑。
- 本地 `data/assessment/agent/<run>/pairs.json` 仅含批次信息、公开候选、事实、通过校验的展示意见和诊断，未通过的草稿不落盘。复算从快照读取，不重新生成题面或调用模型。报告位于 `data/verification/agent/<run>/`。
- 同题比较核对题面、数据版本、预算与调用模式。另报双方均完整交付的交集和逐题结果。用量缺报时，`paired-usage.md` 单列双方都报告用量的题，包括已计量的失败。比较争抢对象和末选原文，未知单列。多出的分歧不等于更好的战术判断。
- `alignment` 独立读取存档中的展示文字，核对两名搭档、预判对象和反制分路。依次报告可查交手的意见数（`available`）、直接引用数（`direct`）、对阵双方吻合数（`aligned`）、仅作背景数（`background`）。`--check` 遇到错配、无法识别的旧格式或某角色完全缺席时失败。单题漏交由上面的评审完整性检查负责。核对不能判定技能和打法是否有效。

### 双选建议盲评

只比较双方都完整交付的题，按事实契合、阵容配合、对手预判和临场应变分别评分。离线页面可以直接交给教练，支持导入和导出进度。随机顺序的还原信息单独保存在本地批次目录，页面不含组别、耗时、原题号或程序对比结论。

```sh
# 同一批单、双评审。只导出本地 blind.html
uv run --locked python -m eval.agent.pairs.blind --run pairs-b
# 收回填完的 JSON 后还原评分。重复、漏填或其他批次的答卷会被拒绝
uv run --locked python -m eval.agent.pairs.blind --run pairs-b --ratings ratings.json
# 跨版本同一评审组，默认双路
uv run --locked python -m eval.agent.pairs.blind --compare pairs-b pairs-c --arm dual
# 获授权后才可调用模型评分。两次独立请求交换 A、B 位置，最多每题两次
uv run --locked python -m eval.agent.pairs.blind --run pairs-b --live --max-calls 60
# 从已存的评分复算，不读取连接
uv run --locked python -m eval.agent.pairs.blind --run pairs-b --model-ratings
```

换位盲评独立于应用，复用同一套校验、落盘和请求上限。每次只发送匿名题面、候选、依据与已通过核验的意见，每次输出上限 2,000 Token。首票失败会跳过反向请求。整题占用两个名额，同一命令续跑时只补明确未发送的方向。不会自动重抽失败项。两次评分还原后须一致，难判断、换位不稳定和缺失分列。模型可能偏爱自身表达，匿名也无法完全消除文风差异，最终仍需教练判断。

## 样本和证据范围

| 主套件 | 模拟任务 | 模拟轮次 | 真实模式轮次 | 真实请求上限 | 核对内容 |
|---|---:|---:|---:|---:|---|
| `synthetic` | 15 | 20 | 11 | 17 | 人工标注候选、直答、可选工具、局面更新和异常 |
| `review` | 4 | 7 | 7 | 15 | 真实赛事、英雄、战队、选手、对阵及跨届追问，搭配合成本手局面 |
| `replay` | 105 | 105 | 105 | 70 | 每局分别查候选、补齐五路、查询历史关系样本量 |
| 合计 | 124 | 132 | 123 | 102 | 常规 115 题，另有 9 题只在模拟模式注入故障 |

- 回放中 35 条确定性候选问题直接生成可复核名单，不调用模型。合成与复盘中的工具专项题显式要求调用工具，继续覆盖参数、引用和故障拦截。
- 合成题的六轮对话包含本地分路核对和确认禁用后更新合法池。九种故障为越权、参数错误、遗漏、并行、重复调用、错误引用、非法示例英雄、超时和上游异常。只有在预期阶段得到预期处理才通过。
- 复盘标准事实由发布库独立聚合，再与全量报告交叉核对。以盾山和钟馗的混合题为例，先查钟馗对阵盾山的普通局胜率，再另发关闭工具的本手建议请求，检查没有带入整届数字。赛事追问只传上次问题和结构化查询范围，重新查数。
- 回放复用[年总短窗](../datasets/README.md)和公开时间审计。赛事 `20260004` 的参考期 8 场 30 局在目标期 8 场 35 局之前冻结。每局取红方末选前 19 手，按战队跟踪同系列消耗和换边。双选内部按 ID 排列，隐藏末选、赛果和后续信息。评估池和分路仅来自参考期，比赛服版本及完整图鉴未知。补位用独立匹配法核对，资料不足也要正确说明。关系题核对参考范围和样本局数，不评价战术价值。
- 扩展实验另有 39 个独立任务、42 轮，4 个同题改写和 2 个故障场景单列。两套合计 154 个常规任务、165 轮，包含同一局面的不同目标，不能当作 154 局独立比赛。扩展实验只模拟模型，使用独立入口与版本记录，不能把扩展 JSON 当作主套件答卷。

## 如何读报告

主套件的每个批次独立保存答卷与报告。跨版本对照使用上面的 `--compare` 命令。扩展实验另行生成混合咨询与跨届任务的配对报告。

| 目录 | 文件 | 用途 |
|---|---|---|
| `data/assessment/agent/<run>/` | `manifest.json`、`traces.jsonl` | 版本、范围、预算与逐轮脱敏轨迹 |
| `data/verification/agent/<run>/` | `report.md`、`metrics.json` | 各题组逐轮指标和有效分母 |
| 同上 | `tasks.md` | 区分常规任务与故障注入，按整段对话统计完成情况 |
| 同上 | `cases.csv`、`failures.md` | 逐轮检查结果、失败状态及原因，用题号和轮次定位轨迹 |

主报告按轮评分，整项任务要求所有轮次通过。失败计入适用分母，缺失或不适用显示「—」。比例按事件发生率统计，↑ 越高越好，↓ 越低越好，不计算加权总分。

| 维度 | 判定方法 |
|---|---|
| 路由和授权 ↑ | 从请求中的局面、工具集合、必选策略和请求顺序识别路径，核对后续请求已关闭工具。扩展实验另查混合意图是否全部完成。 |
| 工具选择、参数和执行 ↑，遗漏 ↓ | 区分模型尝试与 LangChain 实际执行。必需查询要选对工具、参数和调用编号并成功执行。遗漏也计为选择及参数失败。可选轮可不查。 |
| 引用和完整性 ↑，越界 ↓ | 核对执行、证据和引用编号，检查示例英雄、事实行、赛事对象和筛选项。候选要求完整名单和未知分路数。关系题查工具回填和参考范围。 |
| 事实、明确推荐和成功 ↑，非法候选 ↓ | 核对指定事实、局面及名单，明确推荐按约定句式提取并检查是否在合法池。单轮所有适用检查和状态均符合才通过。无明确推荐不能靠零非法候选通过。 |
| 继承和混合隔离 ↑，泄漏 ↓ | 检查最近三轮有效交流、复盘范围和最新局面。本手建议不得复用复盘响应、工具或统计。 |
| 拦截和异常处理 ↑ | 拦截只统计越权、并行、错误参数及重复调用，异常处理覆盖全部注入。结合执行次数和返回状态判断。 |
| 请求、Token、P50/P95 延迟 ↓ | 计模型 HTTP 请求，逐轮 Token 仅统计有请求且用量完整的轮次。延迟覆盖咨询开始到返回或终止，分位数取最近秩。 |

按任务汇总时，先将各轮耗时相加，再计算任务耗时的 P95。只有确认没有模型请求的任务才按零 Token 计入，另报有请求任务的用量覆盖率。越权尝试、实际越界均按适用轮次计，拦截率以有越权尝试的轮次为分母。中断、预算耗尽和响应不完整归入未完成，其他未通过项归入失败。

模拟响应只验证程序行为。模拟调用缺少真实用量和网络延迟，不能推断真实模型选工具、作答、成本或在线速度。开放式回答只检查可识别的事实和明确约束，句式提取可能漏判，战术优劣未评分。

## 文件组织与扩题

- `schemas.py` 定义用例、观察、清单和评分。`cases/fixtures/` 存固定题面。各组构造器单独标注允许及必要工具、参数、事实、范围和完成条件。新增题目使用唯一 ID，不从被测路由生成预期。
- `__main__.py` 分派命令。`runner.py` 调用实际 `coach.consult`，`mock.py` 只替换模型传输。`trace.py` 用请求级 HTTP 钩子和 LangChain 本地回调观察请求、工具及答复，调用编号取摘要。新版轨迹另带 runtime，通过 Trace ID 关联已脱敏的运行步骤、预算和引用，冻结版不回填未观测的步骤。仅保留判定所需的字段，不存密钥、请求头、原始对话、模型原文或内部推理。无法从轨迹重建任意新评分所需的自由文本。
- `records.py` 管理批次。`metrics/` 分维度判定，`scoring.py` 汇总逐轮结果，`report.py` 生成报告，`compare.py` 做同题对比。修改判定后运行 `uv run --locked pytest -q eval/tests/agent`。
- `benchmark/` 保留 A、B、C 三组独立运行及复算说明。`comparison_check.py` 直接验证跨届图，绕过自然语言路由。重测时用新的输出目录，例如 `uv run --locked python -m eval.agent.comparison_check --output data/verification/agent-comparison-repeat`。

- 回填大小诊断核对候选简写能否从局面无损还原，报告请求体字节数。用 `uv run --locked python -m eval.agent.payload_check --output data/verification/agent-payload` 生成独立报告，不增加任务数。
