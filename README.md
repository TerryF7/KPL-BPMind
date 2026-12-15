# KPL-BPMind

面向《王者荣耀》职业赛事的 BP 咨询 Agent 与复盘工作台。教练可以在模拟禁选时查询历史数据、比较阵容，并核对每条建议的依据。

[在线模拟器](https://terryf7.github.io/KPL-BPMind/) · [功能展示](demo/README.md) · [Agent 架构](docs/architecture.md#bp-agent-架构) · [评估](#评估) · [本地运行](#本地运行)

在线版支持全局 BP、巅峰对决、英雄图鉴和赛事复盘。禁选按 [2026 年 KPL 赛事规则第 6 节](https://pvp.qq.com/web201706/newsdetail.shtml?tid=792782) 校验。AI 辅助仅在本地开发模式下提供。

[![KPL-BPMind 功能展示：BP 模拟与胜率预测、AI 禁选推荐、赛事数据问答、Agent 执行轨迹和赛事分析](demo/features.webp)](demo/features.webp)

## Agent 如何辅助 BP

> 2025 年夏季赛鲁班大师的一抢率是多少，本手还能禁哪些游走？

Agent 分别查询历史数据和当前局面。蓝方有 114 次机会一抢鲁班大师，实际选了 77 次（67.5%）。本手可禁的游走英雄则从规则引擎给出的合法名单中，按当年职业比赛分路筛选。

- **赛事问答**　LangChain 按当前局面开放只读工具，服务端核对引用和数据来源。跨届比较由 LangGraph 并发查询，单项超时重试一次，仍失败则标明缺失项并保留其余结果。
- **BP 推荐**　先核对分路，再按当年职业禁选偏好排序，近期比赛权重更高。首轮看 BP 率、出场次数和先选权，二轮禁用针对对手空缺分路，兼顾保护己方和拆散对方组合。连续两手选人时一次推荐一组搭档。

## 评估

### 1. Agent

[六模型实测](docs/agent-models.md)覆盖 115 项任务、123 轮对话，检查工具选择、参数、引用和上下文继承。扣除 36 项纯本地任务后，Sol 和 Astra 各通过 79/79 项，Mini 通过 76/79 项。测试代码对应 `30e7563`，早于比赛分路改版。

使用相同的模拟响应脚本和本地数据，单次查询通过 **16/39** 项任务，多步查询通过 **39/39** 项。在其中 20 道混合题上[单独切换规划器](eval/agent/benchmark/README.md#只切换任务规划器)，同时答对一抢率和完整名单的题数从 0 道增至 20 道。

### 2. BP 推荐质量

用 2026 年 KPL 年度总决赛前的 1,234 局比赛统计当年职业偏好，再用总决赛的 238 局普通局[回测蓝方一抢](eval/recommendations/README.md#全年职业选择对照)。两组共用每局一抢前的候选池，只调整历史比赛权重。

| 历史比赛权重 | 实际一抢进入推荐前五的局数 ↑ | Hit@5 ↑ |
|---|---:|---:|
| 等权 | 171/238 | 71.85% |
| 每早 90 天权重减半 | 192/238 | 80.67% |

该指标衡量推荐与职业选择的一致性，无法据此推断比赛胜率。

## 项目结构

| 目录 | 内容 |
|---|---|
| [demo/](demo/) | 功能展示图和操作示例 |
| [docs/](docs/) | [系统架构](docs/architecture.md)、[六模型实测](docs/agent-models.md)和 [BP 实验记录](docs/bp-experiments.md) |
| [frontend/](frontend/) | [模拟器与导航](frontend/src/app/)、[本地 AI 助手](frontend/src/assistant/)、图鉴和赛事页面 |
| [backend/](backend/) | [FastAPI 服务与 Agent](backend/bpmind/)、[共用的赛事规则与数据读取](backend/kpl_core/) |
| [analytics/](analytics/) | 赛事统计、模型训练与网页数据生成 |
| [eval/](eval/) | 离线评估、题库、测试和复现说明 |
| [scripts/](scripts/) | 数据集校验与赛后数据导出 |

## 本地运行

推荐使用 Node.js 24、Python 3.12 和 uv。

```sh
git clone https://github.com/TerryF7/KPL-BPMind.git
cd KPL-BPMind
npm --prefix frontend ci
npm --prefix frontend run dev
```

首次启动会自动下载并校验 [KPL-Dataset v0.3.0](https://github.com/TerryF7/KPL-Dataset/releases/tag/v0.3.0)（约 71 MiB）。下载失败时，可将 `KPL_DATASET_PATH` 设为同版本 `kpl-data.sqlite3` 的绝对路径。

### 启用 AI 辅助

在项目根目录另开终端启动后端，然后在网页中开启「AI 辅助」。

```sh
uv run --locked --group analytics uvicorn bpmind.api:app --host 127.0.0.1 --port 8000 --reload --reload-dir backend --reload-dir analytics
```

分路核对、候选查询和[胜率预测](analytics/models/README.md)无需密钥。自由问答和模型推荐需配置 OpenAI、OpenRouter 或兼容接口，会向所选服务发送问题、局面和相关证据，可能产生费用。

可以直接在「赛事问答」提问，无需先打开「赛事分析」或手动生成报告。助手优先复用同版统计，缺少时在本地按需计算，完成后自动继续回答。

- 查询 BP 率、战绩和英雄池时，复用或生成与「赛事分析」共用的基础统计。
- 查询条件选择、赛段或校正表现时，只拟合所问的那届赛事。追问「那重抽区间呢？」时，按系列赛重抽 500 次，展示校正系数的第 5 至第 95 百分位数。

首次计算可能需要等待，可在「执行轨迹」查看进度。计算范围与缓存规则见[赛事分析说明](analytics/README.md#本地助手)。

## 测试与构建

```sh
uv run --locked pytest -q
npm --prefix frontend test
npm --prefix frontend run build
npm --prefix frontend run check:pages
```

[Agent 合成测试](eval/agent/README.md#运行)无需赛事库或模型密钥。完整实验的样本划分、数据准备和复算命令见[评估说明](eval/README.md)。

## 许可证

原创代码采用 [MIT 许可证](LICENSE)。第三方赛事记录、游戏素材和商标归各自权利方所有。
