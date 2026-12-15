# BP 质量与规则对照

`uv run --locked python -m eval --split finals` 用[年总短窗](../datasets/README.md)生成[统一报告](report.py)。另外两个切分为 `development` 和 `replication`。需要评估模型时，按[答卷说明](../recommendations/README.md)指定批次。

## 按主题查找实验

| 问题 | 入口 | 读报告时关注 |
| --- | --- | --- |
| 终局阵容能否分路 | [结构](structure.py) | 已知冲突和缺少资料分开统计，同局跨位置与同位置互换分别比较 |
| 职业队近期偏好什么选择 | [遮一人](masking.py) · [偏好](preference.py) | 全部十个位置的对数损失、Brier、搭档相对分路热度的改善。未见英雄合并计分 |
| 上一局消耗能否解释下一局真实 Ban | [五人集合](ban_set.py) · [同日匹配](matched_bans.py) · [条件概率](ban_probabilities.py) | 第 2–5 局的整组 Brier、覆盖率、英雄对恰好禁一人时的二元 Brier。两种损失量纲不同 |
| 建议能否执行、是否随局面变化 | [末选](../recommendations/pick.py) · [双选](../recommendations/double.py) · [排序](../recommendations/ranking.py) · [证据](../recommendations/evidence.py) | 有效交付、全题补齐、换位响应、等长名单两两排序和结构化证据三题全对率 |
| 末段有没有更好的可行替代 | [双方选项](../recommendations/endgame.py) · [最坏回复](../recommendations/minimax.py) | 末禁、第四选的双方选择空间、最少保留数与相对热度的差额。首手只用参考期选定，其他系列赛仅用于复核 |

[模拟题](../recommendations/scenarios.py)遵循 [2026 KPL 赛事规则第 6 节](https://pvp.qq.com/web201706/newsdetail.shtml?tid=792782)（2026-01-14 发布，6 月版）。同队同类动作按固定哈希排列。正式目标期 700 个动作都有手次范围，其中 490 个动作能确定具体手次，另外 210 个动作属于 105 轮双选，轮内先后未知。逐手题仅检验模拟局面，不能据此推断真实逐手命中率。阵容偏好、补位和搜索差额均不能解释为胜率收益，无需专家评分。
