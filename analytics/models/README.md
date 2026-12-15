# 单局胜率与 BP 回放

估计两种概率。赛前模型只接收双方阵营、战队、当局五人集合和有赛前依据的分组。锁阵模型增加已确认的两组英雄。两者的差值衡量阵容信息对应的预测变化，不能推断改选英雄能多赢多少局。

[本地 Web 胜率预测](live.py)和离线验证共用这些模型，BP 规则独立运行。只需已有的 NumPy、SciPy，完整对照需要 2019 赛季起的历史比赛。下列例子在项目根目录用 `uv run --locked --group analytics python` 执行。

```python
from datetime import date
from contextlib import closing
from kpl_core.dataset import connect
from analytics.events import events
from analytics.models.strength import Fixture, PLAYERS, Strength
from analytics.models.draft_signal import Book

with closing(connect()) as db:
    event, = events(db, "20260004")

day = date(2026, 10, 10)
ref = [g for g in event.drafts if g.timed and g.end[:10] < day.isoformat()]
target = next(g for g in event.drafts if g.day == day.isoformat())
fixture = Fixture.before(target)
model = Strength.fit([g for g in ref if any(s.known for s in g.teams)], day, PLAYERS)
prior = model.project([fixture])
print("未做二次校准的蓝方赛前概率", prior.probability[0])
book = Book.fit(ref, day, event.id)
picks = tuple(team.picks for team in target.teams)
print("各组阵容项的蓝方对数胜算增量", book.evaluate([fixture], [picks]))
```

例子只使用同届已完赛的普通局，不能与使用更长历史、按开发期参数校准的报告直接对照。生产预测应使用真实已知的五人集合。复盘中假设当前五人已知，姓名经排序后才输入模型，隐藏选手与英雄的对应关系。没有可靠名单时应另作对照。

## 本地 Web 预测

在本地「AI 辅助」中开启「胜率预测」。只需启动 Python 服务，无需连接大语言模型。首次请求在工作线程中拟合，后续按上海日期复用。固定参数来自 v0.3.0 的 Phase 11 主方案 `history/mix`，使用 2019–2024 赛季 6,695 局开发期的时间外预测校准。保留长期英雄和近期热度项。以决策日前最后一个已完赛普通局的日期为数据截止日，向前取 365 天计算实力和阵容项，使用同届最近 21 天的已知手序学习后续策略。2019 年的对局参与早期历史窗口和参数校准，当前战队实力仍按最近一年重算。

- 只有双方战队都在参考期中有实力参数时才计入战队差异。未指定首发和赛前分组，省略相应项。未见过的英雄使用零阵容增量。
- 确认首名英雄后，用已公开的选禁和按战队换边后的全局消耗生成 512 次后续模拟，取自然策略的平均蓝方概率。双选已确认一人时只补另一人。末手枚举，锁阵直接计算。模拟无法完成时会标明仅计已选英雄。当前比赛服版本与历史版本的对应关系未知。
- 本机接口 `POST /api/ai/analysis` 传 `recommendations: false`、`winEstimate: true` 和普通局 `context`。可在 `matchup` 中传 `blueTeamId`、`redTeamId`。全局 BP 第二局起还须传 `blueSpent`、`redSpent`，分别列出当前蓝红两队此前各局选过的英雄 ID。预测不读取模型连接，不接受限定历史窗口的回放请求。
- 赛前和锁阵预测均未通过全部离线验收条件。此功能为实验性估计，不能据此报告推荐收益。

## 预测边界

- 以完整系列赛为单位，按比赛日冻结。巅峰对决、时间不可信或目标首日尚未完赛的记录不参与拟合。窗口外不更新。新赛季重新判断 KPL 身份。胜负模型只评至少一方当时已有 KPL 身份的小局，其他队伍不建立单独的战队和个人参数。
- [战队强度](strength.py)使用按时间衰减的 Bradley–Terry 逻辑回归。战队、队内选手、完整五人组是共享及嵌套的高斯随机效应。变更阵容时按实际重叠的队员共享信息。跨队、跨赛季不凭同名继承个人记录。各配置保持完整五人的边际先验方差相同。
- 在后验众数处作 Laplace 近似，以 15 点 Gauss–Hermite 求积得到预测概率。未见过的随机效应保留先验方差。区间仅针对近似后验中的胜率参数，未涵盖模型选型或临场变动。与仅用众数、固定 BT、按日更新的 Elo 和 [Glicko-2](ratings.py) 分别对照。Glicko-2 的日评级期与对称赛前概率是本项目的建模选择，更新公式回归到[原作者算例](https://www.glicko.net/glicko/glicko2.pdf)。
- [阵容项](draft_signal.py)在拟合时控制双方实力，预测时只使用英雄及相关项。选手熟练度按此前比赛日的队内英雄使用次数做一对一最优匹配。近期项可传已知的比赛服版本，传入时只匹配该版本。缺少版本记录时用赛事和日期近似，长期项另作对照。
- [交互模型](interaction.py)比较稀疏独立配对和六维共现基底。基底使用参考期全部队伍的共现，不读取胜负。模型学习同边对称矩阵和对边反对称矩阵，交换阵营时阵容增量反号。稀疏英雄对不宜单独解释成克制。
- [校准](calibration.py)仅使用更早赛季的时间外预测。先标定赛前概率，再以其对数胜算为固定起点非负加权阵容增量。锁阵和赛前使用相同的实力基准，不把校准截距的改变算作 BP 贡献。

## 逐轮干预

[策略](policy.py)从参考期提取当时已出现的英雄和已验证的轮次。优先级按可用机会、分路和历史同边及对边选择更新。用五路占用集合保留摇摆位的可能分配，双选合并两个次序的概率。过往分路缺失只说明模拟支持不足，不能替代正式的禁选合法性规则。

[模拟](rollout.py)为自然后续策略和每个候选共用随机数。前一半选择候选，后一半估计模型内差值。不同分支仅保留同时能走完的轨迹，末手精确枚举。可分别改变后续策略、终局打分依据，或传入自己的候选动作组。当前模拟器只接受已验证的可加锁阵项，遇到非加性权重会拒绝运行。

检验模型时，优先看同一批真实目标局的 Log Loss、Brier、分箱校准和按系列赛配对重抽区间。自然策略下的模拟差值、重复选择一致性和实际历史选择的可预测性分开报告。它们都不能直接证明某条建议提高了真实胜率。
