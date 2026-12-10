# BPMind

面向王者荣耀教练、分析师与爱好者的国服 BP 模拟器与辅助工作台，按 **2026 年 KPL** 规则实现。每手禁选由确定性规则引擎严格校验；需要时也可接入本机 AI 服务，获取本手推荐、阵容胜率估计与合法候选核对。

## 核心功能

- **2026 KPL 常规 20 手模拟**：将 `BRBR / BRRBBR / RBRBRB / RBBR` 手顺融入对阵栏底部，槽位与顺序轴同步高亮当前手和下一手。英雄池用红 / 绿区分禁选语义，并在三处同队两连选（红方第 6–7 手、蓝方第 8–9 手与第 18–19 手）支持 1–2 名弹性连点与双槽位实时预览。
- **系列赛、全局 BP 与巅峰对决**：支持 BO1 / BO3 / BO5 / BO7、按战队追踪的全局 BP、换边与对局回顾。BO7 开启全局 BP 并打到 3 比 3 时，第 7 局自动进入**巅峰对决**（也可从顶部一键直接体验）：全英雄池解禁，双方各自盲选 5 名英雄并原子锁定，允许镜像重复并在揭晓后标注「镜像」；默认严格隐藏已锁阵容，另提供「显示已锁阵容」开关方便单人复盘。
- **官方国服英雄图鉴**：一键同步国服官网英雄名单（含元流之子五形态等特殊条目）、职业分路与高清头像。
- **本地 AI 辅助（可选）**：在「AI 辅助」页统一管理功能开关与模型连接（支持 OpenAI、OpenRouter 及自定义 OpenAI 兼容网关）。模拟台可按需开启每手 3–5 名合法英雄高亮（「推荐禁用」/「推荐选用」）、双方阵容胜率估计以及可展开依据的同局聊天。手动模拟全程离线，无需密钥；巅峰对决盲选数据仅留本机，不会外发给模型。
- **KPL 职业比赛数据集**：仓库内置整理好的逐局阵容、赛果、接口 BP 与历史核验记录，支持通过腾讯公开接口增量更新 SQLite、RAG 语料和数据集说明。

## 项目结构

| 目录 | 用途 |
| --- | --- |
| `web/` | BP 模拟器、英雄图鉴与 AI 辅助前端，`web/scripts/` 存放图鉴同步脚本 |
| `bpmind/` | 本机 AI 问答与自动分析服务（FastAPI + CLI） |
| `data/` | KPL 发布数据，包含 `kpl-data.sqlite3`（发布库）、`kpl-data.jsonl`（RAG 语料）与 `kpl-data.md`（覆盖统计与样例） |
| `data/kpl_dataset/` | 数据集工具包：`sources/` 抓腾讯接口，`snapshot/` 构建离线分析快照，`release/` 增量更新发布包 |
| `tests/bpmind/`、`tests/kpl_dataset/` | 后端应用测试与数据集测试 |

## 快速开始

需要 **Node.js 22.13 及以上版本**与 **[uv](https://docs.astral.sh/uv/)**（支持 macOS、Linux 或 WSL），以下命令均在仓库根目录执行。

### 1. 启动 BP 模拟器

先同步国服英雄图鉴，再安装前端依赖并启动开发服务器：

```sh
uv run --no-project --python 3.12 web/scripts/sync_heroes.py
cd web
npm ci
npm run dev
```

启动后在浏览器打开 `http://127.0.0.1:5173/#bp` 即可开始模拟，纯手动模式不需要任何 API 密钥。

### 2. 开启本地 AI 辅助（可选）

另开一个终端，在仓库根目录启动本机后端：

```sh
uv run --locked uvicorn bpmind.api:app --host 127.0.0.1 --port 8000
```

在页面顶部进入「AI 辅助」，选择 OpenAI（默认 `https://api.openai.com/v1`）或 OpenRouter（默认 `https://openrouter.ai/api/v1`），也可以填写自定义 OpenAI 兼容网关；填入模型 ID 和 API Key 后点击「**保存连接**」。保存前会发一次只读请求检测端点和凭证（不触发文本生成），通过后将配置存到当前用户的私有文件（macOS / Linux 权限 `0600`），随时可在同一页面删除。

在模拟台打开对应功能后，可以直接提问（如「本手还能选哪些游走英雄？」）并展开核对工具查询依据。本机后端使用 Deep Agents + LangGraph 驱动聊天 Agent，通过 LangChain 接入模型与只读候选工具；每手自动推荐与胜率估计会合并为一次结构化模型调用。

### 3. 更新 KPL 比赛数据

在仓库根目录执行以下命令，可增量收录 2026 年起腾讯公开赛事接口中尚未入库的新比赛（新小局在结算并公布双方完整阵容后入库，暂缺详情的小局会在下次运行时自动重试）：

```sh
uv run --locked python -m data.kpl_dataset update
```

脚本会保留已收录的比赛和历史录像核验，同步更新 `data/` 下的 SQLite、JSONL、赛事覆盖表和最近一局样例。如果本地已有这三个发布文件和接口响应归档，可以加 `--offline` 离线执行增量更新，或用 `--archive` 指定归档路径。

## 测试与构建

前端单元测试和生产构建在 `web/` 目录下执行（构建产物输出至 `web/dist/`）：

```sh
npm test
npm run build
```

在仓库根目录运行全部 Python 测试（后端应用与数据集测试均使用模拟响应，不需要真实密钥）：

```sh
uv run --locked pytest
```

若要单独校验 `data/` 下的发布包（逐条比对 JSONL 与 SQLite，并核对说明中的样例行号与正文）：

```sh
uv run --locked pytest -q tests/kpl_dataset/test_release.py
```

## 数据与声明

- 仓库内置 [KPL 数据集说明](data/kpl-data.md)、[SQLite 发布库](data/kpl-data.sqlite3)和 [RAG 语料](data/kpl-data.jsonl)。原始接口响应、分析快照和本地英雄资源仅留在用户本机，模型密钥保存在仓库外部。
- 王者荣耀与 KPL 相关游戏数据、英雄名称及美术素材归腾讯及相关权利方所有。BPMind 仅用于个人与团队的 BP 练习、复盘和研究。
