# 赛事分析

在仓库根目录用 Python 3.12 和 uv 运行。离线报告沿用项目锁定的 [KPL-Dataset v0.3.0](https://github.com/TerryF7/KPL-Dataset/releases/tag/v0.3.0)，只读校验通过的发布库。无需 API Key。

```sh
# 发布库全部赛事，含 2019 赛季
uv run --locked --group analytics python -m analytics

# 单届复盘。可用 --output 指定新目录
uv run --locked --group analytics python -m analytics --league 20260004

# 快速复核点估计，跳过系列赛重抽
uv run --locked --group analytics python -m analytics --league 20260004 --draws 0 --output data/analytics/quick
uv run --locked --group analytics pytest -q analytics/tests
```

默认输出到 `data/analytics/full-v<数据版本>-<摘要前12位>-a<统计版本>-m<模型版本>-d<重抽次数>-all/`。单届报告的最后一段换成赛事 ID。每批先在临时目录完整写入 `summary.md` 和 `events.sqlite3`，校验后才移到目标位置。已有结果不会被覆盖。统计口径变化时递增 [ANALYTICS_VERSION](__init__.py)，模型或离线结构变化时递增 [MODEL_VERSION](catalog.py)。`source` 表记录完整摘要、版本、覆盖范围、重抽次数和 UTC 生成时间。开发依赖组包含分析依赖。NumPy 和 SciPy 用于机会计数、稀疏正则回归和一一匹配。

## 本地助手

普通局的 BP 咨询按问题分派只读查询。单届自由问答每轮最多调用一个[赛事工具](../backend/bpmind/agent/review.py)。可查一届赛事的概况、英雄、组合与交手、战队或选手。可用赛事 ID 或带年份的赛事名，明确的追问沿用上一次复盘范围。对阵胜率从应对英雄一方计算，条件选择同时列出候选仍可选时的对照。出现同名选手时需注明战队。模型选取引用行，服务端按调用编号核对并显示原始数字。

明确的一抢率问题在本地查表。本手候选从当前局面独立过滤。[跨届比较](../backend/bpmind/agent/comparison.py)先按战队和选手聚合普通局出场，合并同英雄的所有分路，按次数降序、数字 ID 升序取前三。随后对每名英雄分别查询本届和上一届同类赛事的一抢率。分母是蓝方可一抢的局数，差值用百分点。缺记录或无机会时不计算差值。跨届与单届统计都不可用于受限回放。

响应的 `analyticsEvidence.scope` 保存赛事 ID、查询主题及已解析的实体和筛选条件。客户端将其放入上一条助手消息的 `review`，无需回传旧统计。只切换届次时按同一主题重新查询，选手同时保留原战队约束。上一届按同类赛事的完赛时间确定，春季赛与季前赛、选拔赛与正赛分开。回放或本手请求排除先前的复盘问答对。

[赛事问答](../backend/bpmind/history/tournament.py)先从发布库确认赛事，核对来源、统计版本、表结构、赛事名和场局数。可以直接提问，后端根据所需证据自动补算。

| 示例 | 缺少可用报告时的处理 |
|---|---|
| 2026 年总重庆狼队的胜率是多少？ | 生成基础统计，与「赛事分析」共用网页快照。 |
| 2026 年总重庆狼队各赛段的表现和对手校正 BT 实力如何？ | 只计算该届的完整统计和模型点估计，跳过重抽。 |
| 那重抽区间呢？ | 沿用战队和赛事，按系列赛重抽 500 次并重新拟合，报告校正系数的第 5 至第 95 百分位数。 |

[单届报告](../backend/bpmind/history/reports.py)优先复用符合精度要求的全赛事报告，再检查默认目录的单届报告和 `data/analytics/on-demand/`。完整统计可复用重抽结果。只含点估计的报告无法回答区间问题。按需生成仅使用 0 或 500 次重抽，自定义输出目录不参与查找。样本不足时不报告区间，校正结果不能解释为因果关系或原始胜率的置信区间。

首次拟合由本地后台线程执行，问答显示进度，完成后自动用原查询继续取数。同届并发任务在加锁后复查缓存。单次拟合等待上限为 10 分钟，独立于普通问答的 45 秒预算。取消提问会结束等待，已经启动的拟合可继续生成缓存。跨届比较在单步查询计时前准备基础统计。受限回放和本手推荐不触发整届报告生成。

本手职业偏好默认开启，`BPMIND_CHOICE=0` 可关闭偏好项做对照。实时推荐按当年逐局数据计算，半衰期 90 天。BP 率以全部普通局为分母，同轮选择频率只统计全局消耗已知且该英雄可用的机会。首轮同时看 BP 率、出场次数和首选偏好。二轮禁用在对手空位中比较搭档共现、候选后选交手和战队使用记录，关系证据按候选拟用分路筛选。受限回放只用冻结的参考期。网页分别请求推荐和[本地胜率预测](models/README.md#本地-web-预测)，偏好不改变胜率模型。

## 网页数据

工作台和 Pages 共用[网页导出模块](web.py)。网页独立汇总战绩、禁选、英雄池和组合，不拟合模型，不计算换人效应、条件选择矩阵或重抽区间。离线命令的 `--draws 0` 仍会拟合模型并保留点估计，适合复核完整报告。

网页首次读取缺少快照时由 uv 自动构建。快照位于 `data/analytics/web-v<数据版本>-<摘要前12位>-a<统计版本>-s<格式版本>/events.sqlite3`。修改统计口径时递增 [ANALYTICS_VERSION](__init__.py)，改变网页格式时递增 [WEB_SCHEMA_VERSION](web.py)。读取时校验两个版本及完整 SHA-256。按届核对场数和局数，校验通过后原子替换当前网页快照，其他版本和离线报告保留。

- `uv run --locked python -m analytics.web build` 主动重建网页快照。
- `python3 -m analytics.web index` 输出赛事目录和概览，对应 `analytics-data/index.json`。
- `python3 -m analytics.web 20260004` 输出单届榜单与详情，对应 `analytics-data/20260004.json`。搭配和对位各按两名英雄、局数、首名英雄胜局存一次，查看第二名英雄的对位时反转胜负。
- `npm --prefix frontend run build` 调用 `python3 -m analytics.web all`，按届写入 `frontend/dist/analytics-data/`。浏览器按需加载，免去整库下载和浏览器端 SQL 依赖。网页只保留展示所需的汇总字段，逐轮条件选择和模型区间仍查离线库。
- `npm --prefix frontend run check:pages` 核对文件清单、各届队伍和选手数量、普通局与巅峰对决出场总数、同边组合数及对边遭遇数。SQLite、JSONL 和本地助手不进入静态产物。

### 选手头像

赛事分析与战队历史共用[头像清单](../frontend/src/data/profiles/players.json)。优先取腾讯公开小局记录的 `battle_player_list[].player_icon`。缺失或失效时可核对[腾讯当届选手榜](https://prod.comp.smoba.qq.com/leaguesite/league/player/settle_list/open?league_id=20230003)的 `player_info.player_icon`。每条清单的 `teams` 列出该照片适用的战队 ID 和赛事 ID。新增赛事时需核对当届阵容与统一选手名，不能只按同名沿用照片。

选手榜可能显示转会后的队名。以[2020 世冠正赛](https://prod.comp.smoba.qq.com/leaguesite/league/player/settle_list/open?league_id=20200003)为例，久龙的 23 局、14 胜、平均局长及本人照片均可与当届比赛和同年郑州 MTG 名单交叉核对，历史归属仍用当场战队。EMC 的 QY 与另一队的 Qy 出场统计不同，保留 EMC 的头像缺失。

腾讯小局缺图或错图时，也可核对 [KPL 官网](https://pvp.qq.com/match/kpl/index.shtml)的[历年选手资料](https://pvp.qq.com/match/kpl/js/play-info-1801.js)。德服使用佛山 GK 名单中的独立照片。六点六使用 AG 名单中的照片，按已核实的参赛记录分别关联 BA 黑凤梨、成都 AG 超玩会与上海 RNG.M。

2019 年春季赛部分战报使用比赛当时的 ID。通过同届同队的英雄、战绩和经济核对后，Song、Evildoer、DogRan、Tgod 分别使用小宋、Evd、温旭、风停的官方照片，仅对该届对应战队生效，保留战报名。

网页按需从腾讯图片服务加载头像。照片可能随资料更新，队服不一定对应参赛当季。缺图、来源冲突或加载失败时显示选手名首字。静态构建无需访问头像服务。

## 数据边界

- 按原始 `league_id` 分届，覆盖发布库全部比赛。跨年的 2020 冬冠仍归 2020 赛季。选拔赛与正赛若分属不同 ID 则分开。当前 33 届共 2,906 场、11,269 局。按发布库的 `match_key` 和 `game_key` 关联数据。已有原始 ID 的比赛沿用原 ID 展示，其余用战报键标识。2019 年 5 届共 318 场、1,222 局，其中春季赛 19 局和世冠选拔赛 4 局缺少原始小局 ID。
- 2019 世冠选拔赛的 ESG 缺少战队 ID，网页以战报场次标识该队，换边仍归同队，标为「仅本场」。该届 54 局均未记录分路，保留出场、英雄池和战绩，标为「分路未知」，分路使用率、同分路对照和收缩使用率留空。
- 网页覆盖每届全部参赛战队和出场选手，包含 210 局双方均为非 KPL 战队的比赛。英雄池只计普通局，出场和战绩包含巅峰对决。
- 当赛季参加 KPL 春、夏、秋季联赛的队伍按 ID 取并集，含联赛季前赛。年总和杯赛本身不授予 KPL 身份。离线模型只为这些战队、五人组和选手单独估计表现，保留它们对其他队的 553 局。全部小局均进入英雄统计。
- 赛季回顾可用同年完整名单。历史预测只在该队当年首次出现在 KPL 联赛后识别其身份。按战队 ID 与统一选手名组合计数，跨队、跨届不据同名合并。预测以当前五人已知为假设，隐藏本局选手与英雄的配对和真实分路。
- 复盘保留时间异常的 77 场（含补录的 5 场无完赛时间比赛），预测窗口剔除。分组只采用[有日期的分组记录](teams/groups.csv)，按赛事、赛段和队伍精确匹配。当前可核对 2026 春夏常规赛第二、第三轮和年总擂台赛共 741 局。S/A/B 与大师、精英分别保留，未知留空。
- 全部比赛服版本缺失。英雄统计范围为该届有过 BP 或盲选记录的英雄，未见英雄是否开放无法判断。机会按可观察规则重建，无法排除临时禁用。整届结果可用于回顾，不能用来回放本届更早时间点的决策。

## 表和口径

各业务表用文本字段 `league` 标记赛事。英雄 ID 和队伍 ID 也保留为文本。比率取 0 到 1，空值代表没有分母或证据不足。

| 层 | 表 | 用途 |
| --- | --- | --- |
| 数据核验 | `source`、`events`、`coverage` | 数据集版本与校验和、各届样本和每局的规则、时间、身份标记 |
| 身份依据 | `season_kpl`、`group_sources` | 赛季联赛首场时间，分组材料的发布日期、队伍和链接 |
| 英雄 | `heroes`、`lanes`、`turns` | 禁用、选用、BP 率、胜率、蓝红方、分路及每轮有效机会与选择 |
| 关系 | `conditions`、`allies`、`opponents` | 条件选择、同边共现、对边遭遇和后选情况 |
| 战队 | `teams`、`stages` | 对手校正、整场及小局战绩、阵容数、场内换人、赛段组别 |
| 选手 | `players`、`swaps`、`mastery` | 英雄池、同场人员、固定四人的替换对照、英雄使用与超额胜负 |

### 热度、搭配和应对

普通局 11,178 局按实际发布的手次范围分为 7,635 局 18 手和 3,543 局 20 手。只按轮次还原，双选内部无顺序。58 个空 Ban 占用轮次但不计入英雄禁用。91 局巅峰对决允许镜像，单列双方出场次数。

- 普通局 BP 率为（Pick 局数 + Ban 局数）除以该届普通局数。胜率只以 Pick 为分母。条件一抢率只看蓝方第一次选择时仍可选的局。
- 全局 BP 跟随战队 ID，换边不重置。选人占用同一英雄全部形态，禁用只影响被禁形态。有效 Ban 机会看对手仍可选的英雄。依据为发布库 2019–2026 年实际手次、阵容和[2026 KPL 规则第 6 节](https://pvp.qq.com/web201706/newsdetail.shtml?tid=792782)。历史 18 手直接核对来源轮次。
- 2022 挑战者杯常规赛 BO3 和 2025、2026 挑战者杯单败淘汰赛出现跨局复用或禁用既往已选英雄。保守排除这些赛段第二局起的 183 局，共有 10,995 局可计条件机会。这些局的原始禁选和赛果仍保留在无条件统计。
- `conditions` 固定赛事、手序、轮次、行动方和候选英雄仍可选，只改变此前己方（`own`）或对方（`enemy`）是否已选触发英雄。对照分母也排除不可选局。保留零命中，双选不能给同轮另一人充当先验。各轮机会不能加总为独立比赛数。
- `allies` 每个同边组合仅存一个方向。提升倍数为实际共现频率与两名英雄独立出现时预期频率之比，单位为单方阵容。`opponents` 正反各一行，胜率从 `hero` 看，`picked_later` 表示它在对方英雄之后选出。两行不能相加当样本。

### 强度与熟练度

- **战队**　带正则的 Bradley–Terry 模型使用含盲选的小局胜负，校正蓝红方与对手，非 KPL 对手共享基线。BT 单位为对数胜算，零为模型参考，`neutral_vs_zero` 为中立阵营对基准的模型概率。仅比较同届有交手路径的队伍。组别用于分层，避免把分组编码成固定实力。
- **英雄与关系**　仅普通局，用同一回归同时估计阵营、战队、队内中心化五人组、英雄、同边和反对称对边交互。正负号从所列英雄或组合看。系数是调整后的关联，不可直接当作换人或换英雄的胜率收益。至少覆盖 6 场、3 支使用队且英雄 15 局或组合 10 局才展示系数。
- **换人**　相同出场集合在 `same_appearances` 一起列出。只有同队固定四人、两组各至少 3 局且跨 2 场时，才发布五人组系数差。一个选手若有多个直接对照则等权平均。未排除换人时机、角色及对手选择偏差。全队固定时个人差留空。
- **选手与英雄**　按队、选手、英雄、实际分路统计普通局。有效池为英雄使用分布的信息熵取指数。使用率以同分路出场为分母，向其余同分路选手使用率收缩 10 局。条件使用率只看出场且本队至少有一轮能选该英雄的局。留出本系列，按同届其他场的阵营、战队、阵容和英雄估计预期胜局，`shrunk_delta` 为（实际胜局 − 预期胜局）/（出场局数 + 10）。这是履历代理，数据不含操作细节。
- **稳定性**　`p05`、`p95` 是固定特征和中心化基准，按系列赛重抽并重新拟合 500 次的分位数。正则强度见 [outcome.py](models/outcome.py)。区间反映场间波动，未校正大量英雄对的多重比较，也未隔离版本更替。

## 查询示例

```sql
-- 2026 年度总决赛的蓝方一抢。可一抢时鲁班大师 24 次全部被选。
SELECT name, picks, bans, ROUND(bp_rate * 100, 1) AS bp_pct,
       eligible_first_picks, available_first
FROM heroes WHERE league = '20260004' ORDER BY bp_rate DESC;

-- 先见盾山，再看同侧艾琳和对侧钟馗。两侧分母均要求候选仍可选。
SELECT c.turn, c.context, b.name AS candidate, c.chosen, c.available,
       c.other_chosen, c.other_available
FROM conditions c JOIN heroes a ON a.league=c.league AND a.hero=c.trigger
JOIN heroes b ON b.league=c.league AND b.hero=c.hero
WHERE c.league='20260004' AND a.name='盾山'
  AND ((c.context='own' AND c.turn=7 AND b.name='艾琳')
    OR (c.context='enemy' AND c.turn=6 AND b.name='钟馗'));

-- 当前赛事一名选手的历史使用和对手校正表现。
SELECT t.name, m.player, h.name, m.lane, m.games, m.wins, m.chosen, m.available, m.shrunk_delta
FROM mastery m JOIN teams t USING (league,team) JOIN heroes h USING (league,hero)
WHERE m.league='20260004' AND m.player='梓墨' ORDER BY m.games DESC;
```
