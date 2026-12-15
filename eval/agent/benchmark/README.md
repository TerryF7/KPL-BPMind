# 混合咨询和跨届任务的离线配对

同题报告 `report.md` 与轨迹回放 `panel.html` 在本地输出目录中生成。

在项目根目录运行 `.venv/bin/python -B -m eval.agent.benchmark`。不传分组时仅读已保存的三个 JSON 和校验通过的数据源，按固定任务集核对摘要、重算得分并检查报告。所有分组均用模拟传输，不能传入真实连接。

## 重测

在新的输出目录先运行冻结版本 B，再运行 A 与 C。A、B 必须指向保存的旧版后端，C 使用当前工作区。先按[评估说明](../../README.md#运行全部评估测试)准备赛事库和全量统计。首次运行时，从引入多步咨询前的提交提取旧版后端。已有冻结副本时跳过这一步。

```bash
OLD=data/verification/agent-source/phase1
mkdir -p data/verification/agent-source
mkdir "$OLD" && git archive 1e4af7b0aee14c880582539d94d66e4de5f3e44b backend/bpmind | tar -x -C "$OLD" --strip-components=1
```

分别采集三组轨迹，再生成配对报告。

```bash
OUT=data/verification/agent-benchmark-repeat
for arm in B A; do
  PYTHONPATH=data/verification/agent-source/phase1:backend:. .venv/bin/python -B -m eval.agent.benchmark --arm "$arm" --directory "$OUT"
done
.venv/bin/python -B -m eval.agent.benchmark --arm C --directory "$OUT"
.venv/bin/python -B -m eval.agent.benchmark --directory "$OUT"
```

- A 在隔离的旧版进程内先用一次模拟模型调用选择复盘或本手范围。复盘开放单届 5 个统计工具，本手开放候选和分路查询，局面未提供近期关系范围。禁止传入历史回放。B 使用原路由和单次查询权限。C 由结构化规划处理一抢、混合和跨届依赖，开放问题继续走动态授权。A、B 保留一轮至多一次工具调用的约束，A 因分域多一次模拟请求。每轮的截止时间均为 45 秒。
- 模拟模型按题面词汇和可用工具确定动作，不读取期望值，依据实际结果选择对应事实行。A 的分域脚本只模拟模型接口，未校准模型精度。真实响应质量、费用和模型选择收益需要另行授权。涉及模型请求的任务缺少用量，不能把其他任务的零 Token 外推至整组。
- 39 个独立任务以实体、范围和目标区分，包括赛后一抢、同类赛季追问、混合问法、候选、分路、歧义和跨届。四个改写共享第一道题，两次故障复用同一跨届目标，均单独呈现。每个独立任务只执行一次，P95 按序位计算，不给出性能显著性结论。
- 标准事实由发布库按战队追踪前局消耗、当局一抢前禁用和同英雄形态占用，再与全量报告逐英雄比较。个人前三按普通局合并所有分路，场次并列按数字英雄 ID 升序。混合题需要完整合法名单和正确赛事、英雄及一抢分数同时成立。跨届题核对三人各自出场数、两届 6 项一抢率及三项百分点差，不限定查询完成顺序。澄清须在模型请求前返回。
- 故障只注入 C 中上一届曹操查询。首次超时可恢复，持续超时须保留另外五项且不得给出该英雄的变化值。面板可筛选改写、故障或某组失败，展开步骤查看依赖和首次异常。旧版本仅记录工具执行与模型事件顺序，不推测未观测的分步耗时。
