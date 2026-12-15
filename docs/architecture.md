# KPL-BPMind · BP Agent 与算法架构

## 技术框架总览

```mermaid
flowchart TB
    state["已确认的普通局局面"] --> chat["BP 咨询 · LangChain / LangGraph"]
    state --> rank["本手推荐 · 结构化输出"]
    state --> win["胜率预测 · 统计模型"]
    hist[("历史赛事 · SQLite")] -->|按决策时间截断| ref["参考比赛"]
    ref --> rank
    ref --> win
    hist -->|复盘查询| chat
    hist -->|按时间窗回放| evals["离线评估"]
```

[规则引擎](../frontend/src/draft/series.ts)决定哪些英雄可选。[Agent](../backend/bpmind/agent/__init__.py)处理问答，[自动分析](../backend/bpmind/services/analysis.py)独立于聊天记录。

## BP Agent 架构

[离线回放](../eval/agent/demo/replay.html)中的「工具调用」走下图的模型路径，「混合提问」和三个跨届场景走可核验的固定路径。入口按本轮请求决定是否读取模型连接。

```mermaid
flowchart TB
    chat["咨询请求 · 已确认局面与问题"] --> scope["限制历史 · 受限回放只留当前问题"]
    scope --> local{"本地分路核对？"}
    local -->|是| lanes["枚举可行分路"]
    local -->|否| plan{"能拆成已知任务？"}
    plan -->|事实与名单| mixed["分别查赛事与当前合法池"]
    plan -->|跨届比较| compare["LangGraph · 依赖图"]
    plan -->|范围不完整| ask["请求澄清"]
    plan -->|开放问题| policy["TurnPolicy · 按本轮授权"]
    policy -->|无工具| direct["模型直答"]
    policy -->|有工具| model["LangChain · 模型选择查询"]
    model --> gate["校验工具名、参数和次数"]
    gate --> tool["执行一次只读查询"]
    tool --> cite["撤下工具 · 回填结果与引用约束"]
    cite --> verify["按调用编号核对引用和事实行"]
    lanes & mixed & compare & ask & direct & verify --> reply["回答、证据与请求级轨迹"]
```

### 跨届查询如何处理超时

```mermaid
flowchart LR
    pool["普通局英雄池<br/>合并分路后取前三"] --> rates["三名英雄 × 两届赛事<br/>最多同时查询三项"]
    rates -->|成功| facts["保留计数与可选机会"]
    rates -->|临时读取故障| retry["剩余时间内重试一次"]
    retry -->|成功| facts
    retry -->|仍失败| missing["记录缺失项"]
    facts --> join["按英雄与届次汇总"]
    missing --> join
    join --> out["仅当两届都有有效分母时计算差值"]
```

如果曹操上一届的数据始终超时，系统仍可返回当届的 1/468。上一届的次数未知，不能记作 0。回放中的「首次超时」和「持续超时」对同一项注入故障，可直接比较恢复结果。权限不符会中止越权查询，不进入重试分支。

[规划器](../backend/bpmind/services/planning.py)先识别可直接核验的查询。例如问某届英雄一抢率和本手有哪些游走可禁，前者只读[赛事统计](../backend/bpmind/history/tournament.py)，后者由当前合法池生成。需要模型的子任务再由[路由](../backend/bpmind/services/routing.py)分配权限。混合提问中的本手建议独立发送，不接收整届统计，也不开放工具。候选、复盘事实行、分路与近期关系均在服务端校验，战术推断仍需教练判断。

[跨届图](../backend/bpmind/agent/comparison.py)复用 LangGraph，固定三个节点，适合依赖已知且能直接核验数字的任务。普通局英雄池先合并分路，再并行读取前三英雄在两届同类赛事的一抢统计，最后汇总有完整分母的差值。单项最多两次尝试，每次 2 秒，最多并发 3 项，整个图 8 秒。仅暂时性读库故障可重试，缺失项不填数。[缓存](../backend/bpmind/history/comparison.py)绑定数据来源版本、快照文件身份、授权赛事和英雄，命中前后确认来源仍有效。固定图只覆盖指定任务，对更一般的跨届分析仍需新增查询和验收。

### 上下文与可观测性

[前端](../frontend/src/assistant/chatMemory.ts)只续接同局已确认前缀的最近三轮有效交流。战队、换边、赛制、局号或图鉴版本变化会重置会话。撤销改选后剔除其他分支，跨局消耗始终由规则引擎计算。[后端](../backend/bpmind/services/conversation.py)为历史问答对预留 6 KiB 文本预算，复盘沿用已解析的对象和筛选条件，重新查数。本手只接受用户明确声明的风格偏好，已确认局面和合法性优先。受限回放丢弃旧消息，只开放决策时允许的数据。

`POST /api/ai/chat` 默认返回 JSON。使用 `Accept: application/x-ndjson` 可接收进度帧和唯一终止帧（已校验的回答或错误）。`X-BPMind-Local-Only: 1` 禁止使用保存的模型连接。[轨迹](../backend/bpmind/services/telemetry.py)按请求关联步骤、耗时、重试、调用编号摘要和引用行，不记录原始对话或凭据。页面只在本次会话内回放，取消后关闭模型客户端。每轮最多 45 秒、48 个轨迹步骤、3 次模型请求。单次输出上限通常为 1,000 Token，独立的「这一轮的 BP 推荐」为 2,000 Token，含模型推理用量。累计用量达到供应商已报告的 65,536 Token 后不再发起下一次请求，单次响应可能跨过阈值，缺报时用量显示未知。

独立的本轮推荐只发一次直答请求。服务端根据已确认的禁选手序判断本手是禁用、单选还是连选首手，将阵营、人数和回答长度写入提示。只保留已确认偏好，不将上一条候选名单发给模型。用户自行追加问题时沿用常规会话策略。

若模型达到输出上限、未说明原因就中断或只给出空正文，服务端丢弃草稿，轨迹分别记为 `output_limit`、`incomplete_reply`、`empty_reply`。此时仅返回本地分路核对，选人阶段同时展示可行补位方案，轨迹标为 `partial`。模型拒答、内容过滤、错误工具调用或引用校验失败仍会中止。

### 一次候选查询如何得到证据

```mermaid
flowchart LR
    pool["本手合法池"] --> sample["按英雄 ID 对齐比赛分路"]
    sample --> tool["全部或指定分路"]
    sample --> unknown["当届未出场的合法备选"]
    tool --> model["模型引用候选"]
    model --> verify["核对调用编号与英雄 ID"]
    verify --> result["从工具结果生成名单"]
    unknown --> result
```

[候选工具](../backend/bpmind/tools/legal_heroes.py) · [调用约束](../backend/bpmind/agent/middleware.py) · [引用校验](../backend/bpmind/agent/graph.py)

[赛事分路](../backend/kpl_core/lanes.py)从已复核的 KPL 赛事中取决策日前最近结束的一届。赛事和全部系列赛均须在截止日前结束。只保留普通局中两队各五人、位置完整且不重复的战报，按英雄 ID 统计各位置出场局数，降序排列。出现一次即可作为可能分路。图鉴中的官方位置及缺失时的补充值独立展示，不参与比赛统计。战报位置不能证明局内实际走线。

[前端](../frontend/src/heroes/catalog.ts)将原图鉴分路保存为 `catalogLanes`，从 `analytics-data/lanes.json` 生成比赛 `lanes`。图鉴和模拟器共用筛选器。当前模拟请求只在 `bpReference` 指定上海决策日，[服务端](../backend/bpmind/history/lanes.py)用同一查询重新生成已选英雄和合法候选的分路。模型读取 `laneSample` 和与分路顺序对应的 `laneGames`。赛事无法读取时保留合法池，说明样本不足。受限回放保留各自冻结的参考期分路，合成测试使用题面，不取最新赛事。

完整名单先列本届出场英雄，再列本届未出场的合法备选。指定分路时只统计对应位置有记录的英雄，第二组独立展示，其他位置已出场的英雄不进入第二组。前端用提问时的合法池复核名单、顺序和未出场人数。本手推荐对模型选出的合法结果稳定分组，组内保留模型排序。自由回答通过提示要求区分样本，无法保证模型总能遵循。比赛分路与搭配、应对查询的 60 天窗口分别标注。

## 本手推荐

```mermaid
flowchart TB
    context["已确认禁选与合法池"] --> gaps["可行分路与空位"]
    ref["决策日前最近一届适用赛事"] --> relations["搭配与应对频率"]
    ref -.->|可选实验| choice["职业偏好 · Choice"]
    context --> prompt["模型快照"]
    gaps --> prompt
    relations --> prompt
    choice -.-> prompt
    prompt --> rank["模型排序与理由"]
    rank --> check["校验数量、唯一性与合法性"]
```

[近期关系](../backend/bpmind/history/relations.py)只参考决策日前 60 天内已完赛的系列赛。[职业偏好模型](../analytics/models/choice.py)按轮次可选机会、分路和双方英雄共现估计选择倾向。[偏好分数](../backend/bpmind/tools/preference.py)只补充推荐依据，不缩小合法池。

## 胜率预测

```mermaid
flowchart TB
    history["阵营、战队与历史赛果"] --> bt["时间衰减 Bradley–Terry"]
    bt --> pre["校准赛前概率"]
    draft["已确认禁选与跨局消耗"] -->|未锁阵| policy["历史策略模拟后续禁选"]
    draft -->|已锁阵| features["长期英雄表现与近期 BP 热度"]
    policy -->|每条完整轨迹| features
    pre --> score["赛前对数胜算 + 阵容增量"]
    features --> score
    score -->|转为概率后取期望| win["蓝方胜率"]
```

[战队实力](../analytics/models/strength.py)提供赛前基准，[阵容模型](../analytics/models/draft_signal.py)估计英雄信息的增量。[后续模拟](../analytics/models/rollout.py)按[历史策略](../analytics/models/policy.py)补全阵容，末手精确枚举。[校准模型](../analytics/models/calibration.py)使用开发期的时间外预测拟合权重。

**[本地胜率预测](../analytics/models/README.md#本地-web-预测)未指定首发，不能直接套用回测指标。** 模型根据已确认禁选、双方战队 ID 和跨局消耗估计胜率，首选后模拟剩余禁选，锁阵后直接计算。

[前端](../frontend/src/assistant/useBPAnalysis.ts)分别请求、缓存和重试推荐与胜率预测。单独预测胜率无需连接大语言模型，未确认的推荐英雄不计入阵容。

## 离线评估框架

### 历史赛事数据流转

```mermaid
flowchart TB
    db[("历史普通局")] --> split["按完整系列赛划分时间窗"]
    split --> ref["冻结参考比赛与基线"]
    split --> target["目标局按任务隐藏待预测信息"]
    ref --> predict["仅用当时可见信息预测"]
    target --> predict
    predict --> compare["对照真实选择或赛果"]
    compare --> interval["按系列赛配对重抽，估计 95% 区间"]
```

[2026 年 KPL 年度总决赛](../backend/kpl_core/competitions.py)为正式留出赛事。推荐短窗覆盖 8 场 35 局，胜率主检验按周滚动，覆盖 36 场 169 局。两组样本有重叠。

| 评估对象 | 对照与指标 |
| --- | --- |
| 推荐可执行性 | 用合成局面检查分路补齐、双选衔接和换位响应，与规则基线比较。 |
| 历史选择一致性 | 依次加入近期关系、职业偏好，比较真实末选的 Hit@3。 |
| 胜率预测 | 同局比较近 21 天 Bradley–Terry 基线、校准赛前与锁阵预测，报告 Log Loss、Brier 和分箱校准误差。 |
| 逐轮模拟 | 自然策略与候选分支共用随机数。前半样本选择候选，后半样本估计模型内胜率差。 |

[胜率回测](../analytics/models/README.md#预测边界)假定双方首发已知。赛前与锁阵模型均未通过全部验收条件。Hit@3 只衡量历史一致性，模拟胜率差不能证明换选收益。
