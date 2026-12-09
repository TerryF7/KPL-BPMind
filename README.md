# BPMind

面向王者荣耀教练、分析师与爱好者的国服 BP 模拟器与辅助工作台，按 **2026 年 KPL** 规则实现。每手禁选由确定性规则引擎校验，也可按需启用本机 AI 服务获取本手建议、估算阵容胜率与核对合法候选。

## 核心功能

- **2026 KPL 规则模拟器**：将常规 20 手顺序（`BRBR / BRRBBR / RBRBRB / RBBR`）融入对阵栏底部，槽位与顺序轴同步高亮当前手与下一手；英雄池按禁用红 / 选用绿区分语义高亮，并在三处同队 2 连选（红方第 6–7 手、蓝方第 8–9 手与第 18–19 手）支持 1–2 名弹性连点与双槽位实时预览。
- **系列赛与全局 BP**：支持 BO1 / BO3 / BO5 / BO7、按战队追踪的全局 BP、换边、对局回顾与 **BO7 第 7 局巅峰对决**——全英雄池解禁、双方各自直接盲选 5 名英雄并原子锁定，允许镜像重复并在揭晓后标注「镜像」，默认严格盲选隐藏已锁阵容，同时提供「显示已锁阵容」开关方便单人复盘，并支持顶部一键进入巅峰对决模拟。
- **官方国服英雄图鉴**：一键同步国服官网英雄名单（含元流之子五形态等特殊条目）、职业分路与高清头像。
- **本地 AI 辅助（可选）**：在独立「AI 辅助」页统一管理功能开关与模型连接（支持 OpenAI、OpenRouter 及自定义 OpenAI 兼容 API 地址），在模拟台按需开启每手 3–5 名合法英雄高亮（「推荐禁用」/「推荐选用」）、双方阵容胜率估计及可展开依据的同局聊天。手动模拟全程离线，无需 API 密钥；巅峰对决盲选数据仅留本机，不外发模型。
- **KPL 比赛数据集**：提供逐局阵容、赛果、接口 BP 和历史核验记录，可通过腾讯公开接口增量更新 SQLite、RAG 语料和数据集介绍。

## 项目结构

| 目录 | 用途 |
| --- | --- |
| `web/` | BP 模拟器、英雄图鉴和 AI 辅助界面。`web/scripts/` 存放图鉴同步工具 |
| `bpmind/` | 本地 AI 服务与问答命令 |
| `data/` | 数据集工作区。根目录的 `kpl-data.sqlite3`、`kpl-data.jsonl` 和 `kpl-data.md` 分别是发布库、RAG 语料和介绍 |
| `data/kpl_dataset/` | 数据集代码。`sources/` 读取腾讯接口，`snapshot/` 构建离线分析快照，`release/` 更新比赛发布包 |
| `tests/app/`、`tests/kpl_dataset/` | 应用后端测试和数据集测试 |

## 快速开始

需要 **Node.js 22.13 及以上版本**与 **[uv](https://docs.astral.sh/uv/)**（支持 macOS、Linux 或 WSL），以下命令均在仓库根目录执行。

### 1. 启动 BP 模拟器

先同步英雄图鉴，再安装前端依赖并启动开发服务器：

```sh
uv run --no-project --python 3.12 web/scripts/sync_heroes.py
cd web
npm ci
npm run dev
```

启动后在浏览器打开 `http://127.0.0.1:5173/#bp` 即可开始模拟。手动模拟不需要 API 密钥。

### 2. 开启本地 AI 辅助（可选）

另开终端，在仓库根目录启动本地服务：

```sh
uv run uvicorn bpmind.api:app --host 127.0.0.1 --port 8000
```

从顶部导航打开「AI 辅助」，选择 OpenAI 或 OpenRouter，保持默认官方地址（OpenAI 默认 `https://api.openai.com/v1`，OpenRouter 默认 `https://openrouter.ai/api/v1`）或填写自定义 OpenAI 兼容 API 地址，输入模型 ID 和 API Key 后点击「**保存连接**」。保存前会发出一次只读请求验证端点可达性与凭证，不触发文本生成；验证通过后将配置保存到当前用户的私有明文文件（macOS / Linux 权限为 `0600`），可随时在同一页面删除。

在模拟台提问「本手还能选哪些游走英雄？」，即可查看合法名单并展开本次工具查询依据。本机后端使用 Deep Agents 与 LangGraph 运行聊天 Agent，通过 LangChain 接入模型与只读候选工具；自动推荐与胜率估计在每手合并为一次结构化模型调用。

### 3. 更新 KPL 比赛数据

在仓库根目录运行以下命令。默认扫描 2026 年起的腾讯赛事目录与赛程，按官方小局 ID 获取尚未收录的比赛。脚本只使用赛事接口，新小局结算并公布双方阵容后入库。再次运行会重试暂缺详情的小局。

```sh
uv run --locked python -m data.kpl_dataset update
```

发布文件位于 `data/`。脚本保留已收录的比赛及其历史核验，自动更新局数、语料统计和最近一局常规禁选样例。使用 `--offline` 可从本地归档重新运行，`--archive` 可指定归档路径。

## 测试与构建

前端单元测试与生产构建在 `web/` 目录下执行（构建产物输出至 `web/dist/`）：

```sh
npm test
npm run build
```

在仓库根目录运行以下命令，执行应用后端和数据集的全部 Python 测试。模型请求使用模拟响应。

```sh
uv run --locked pytest
```

数据集测试集中在 `tests/kpl_dataset/`。单独验收发布文件时，运行以下命令逐条对照 JSONL 与 SQLite，并核对介绍中的样例。

```sh
uv run --locked pytest -q tests/kpl_dataset/test_release.py
```

## 数据与声明

- 仓库收录 [KPL 数据集介绍](data/kpl-data.md)、[精简 SQLite](data/kpl-data.sqlite3) 和 [RAG 语料](data/kpl-data.jsonl)。原始响应、工作快照和本地生成的英雄资源保存在本机。模型密钥保存在仓库外部。
- 王者荣耀与 KPL 相关游戏数据、英雄名称及美术素材归腾讯及相关权利方所有。BPMind 仅用于个人与团队的 BP 练习、复盘和研究。
