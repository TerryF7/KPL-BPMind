# KPL-BPMind

面向王者荣耀 KPL 的 BP 模拟与复盘工具。模拟器按[《王者荣耀职业联赛（KPL）2026 赛事规则》](https://pvp.qq.com/web201706/newsdetail.shtml?tid=792782)（2026 年 1 月发布，官网 6 月版第 6 节）校验普通局禁选。教练确认后才推进手序，暂选不会提交给助手。

| 使用方式 | 可用功能 | 启动条件 |
| --- | --- | --- |
| 静态模拟器（GitHub Pages） | BP 模拟、战队数据、英雄图鉴 | 构建后只需浏览器。页面不含 AI 入口、模型设置或服务请求代码 |
| 本地工作台 | 同一套模拟器，可按需开启 BP 咨询、本手推荐和胜率估计 | 本机运行前端。开启辅助时再启动 Python 服务，分路核对无需模型密钥 |

KPL-BPMind 统一维护前端和后端。两个入口使用[指定版本](data/kpl-release/kpl-release.json)的 KPL-Dataset 比赛数据。

## 核心功能

- **战队历史查询**。进入「战队数据」，按赛事、对手和日期筛选系列赛，查看系列赛与小局胜率、蓝红方表现、近期战绩和英雄选禁统计。比赛记录与英雄统计可分别点击页码跳页，切回 BP 再回来仍保留筛选和页码。点开比赛可按小局查看双方阵容、选手、分路、已知禁用及腾讯原始记录。
- **模拟 BP 选队（可选）**。点击比分两侧的队名或队标，可只选一方、双方分别选择，或保留 A 队与 B 队。名称和队标随队伍换边，选择随模拟进度保存在当前浏览器。切换或清空战队不会重置比分、禁选或已完成的小局，也不会把战队历史传入 AI 推荐。
- **2026 KPL 常规 20 手模拟**。对阵面板左蓝右红，局次与比分居中。可选边或在「设置」中调整赛制与全局 BP。英雄池提示当前手次和后续动作，完整手序见「规则说明」。红方第 6–7 手、蓝方第 8–9 手与第 18–19 手支持连选。可以逐手确认，也可选满两名后一起确认，提交前可在底栏单独移除任一候选。
- **英雄搜索与暂选**。支持名称、拼音和首字母。输入 `zhouyu` 只匹配周瑜时，可点「查看资料」核对职业和分路，或按 Enter 暂选可用的周瑜。输入 `zy` 同时匹配周瑜和赵云时，需要自行点选。连选时可直接输入第二个名字，核对底栏编号后再确认。只有确认才会推进手序。
- **英雄池翻页与筛选**。按分路和职业组合筛选、跳页或重置筛选都会保留待选英雄。切换工作台页面时，英雄池与图鉴各自保留搜索、筛选和页码。常规局确认后，英雄池清空搜索、返回第一页，保留分路和职业。巅峰对决换方时，两处的搜索和筛选都会清空。不可用的英雄仍可查资料，并会标明本局禁选手次或此前使用的局次。
- **系列赛、全局 BP 与巅峰对决**。支持 BO1、BO3、BO5、BO7 和 BO9，默认 BO5，跨局按战队追踪已用英雄。顶栏的「历史对局」按顺序展示所有已完成小局的禁选阵容、胜方与累计比分。每局赛果旁可更正胜方，改判后的比分须与后续已进行的局次相符。BO9 战成 4 比 4，或开启全局 BP 的 BO7 战成 3 比 3 时，决胜局进入巅峰对决，双方各自盲选并锁定 5 名英雄，可以使用镜像阵容。在「设置」中选择「模拟巅峰对决」可进入独立练习，再从同一菜单返回常规局。
- **官方国服英雄图鉴**。[公开图鉴](frontend/pages/hero-data/catalog.json)提供英雄索引，含元流之子五种形态。点击头像或在搜索只匹配一名英雄时按 Enter 打开资料。用「上一名」「下一名」或左右方向键可按筛选顺序跨页查看，关闭后回到原页。
- **本地 AI 辅助（可选）**。在本地工作台开启「AI 辅助」和「BP 咨询」，可直接核对分路和补位，不需要 API Key。自由提问和自动分析支持 OpenAI、OpenRouter 及自定义 OpenAI 兼容网关。开启本手推荐后，英雄池会按推荐顺序自动置顶并高亮 3–5 名合法英雄，点选可查看理由。另可开启阵容胜率估计。巅峰对决盲选数据仅留本机。
- **KPL 职业比赛数据**。战队查询和 AI 辅助共用核验版 SQLite。可按小局导出赛果和禁选记录，供赛后检索。

## 项目结构

| 模块 | 主要入口与职责 | 测试 |
| --- | --- | --- |
| [frontend/](frontend/) | [模拟器](frontend/src/Simulator.tsx)组合[禁选](frontend/src/draft/)、[英雄](frontend/src/heroes/)和[战队](frontend/src/teams/)功能。仅本地版加载 [AI 助手](frontend/src/assistant/) | [frontend/tests/](frontend/tests/) |
| [backend/](backend/) | [API](backend/bpmind/api.py) 和 [CLI](backend/bpmind/__main__.py) 共用[咨询入口](backend/bpmind/services/coach.py)和[局面与消息定义](backend/bpmind/schemas.py)，API 还提供[自动分析](backend/bpmind/services/analysis.py) | [backend/tests/](backend/tests/) |
| [scripts/](scripts/) | [校验本地比赛库](scripts/check_kpl.py)，[导出赛后 JSONL](scripts/export_jsonl.py) | [scripts/tests/](scripts/tests/) |

前端通用控件放在 [ui/](frontend/src/ui/)，战队数据的构建逻辑和资料放在 [vite/](frontend/vite/)。

后端的 [services/](backend/bpmind/services/) 负责分流请求。[分路核对](backend/bpmind/draft/)可直接在本地完成，自由问答按需加载[模型连接](backend/bpmind/model/)和 [Agent](backend/bpmind/agent/) 的[查询工具](backend/bpmind/tools/)。历史查询通过[只读连接](backend/bpmind/dataset.py)访问比赛库。

## 快速开始

以下命令从 KPL-BPMind 根目录运行。前端需要 Node.js 22.13 或更高版本（推荐 24）和 Python 3。后端、语料导出与图鉴同步另需 [uv](https://docs.astral.sh/uv/) 和 Python 3.12。建议使用 macOS、Linux 或 WSL。

### 1. 准备比赛数据并启动前端

本项目使用 **KPL-Dataset v1.0.0 核验版**。请将本地比赛库放在 `data/kpl-release/kpl-data.sqlite3`。文件已就位时，直接从项目根目录运行以下命令。

```sh
python3 scripts/check_kpl.py
npm --prefix frontend ci
npm --prefix frontend run dev
```

前端和后端直接读取同一份本地 SQLite 文件。数据库不随仓库分发。程序不会联网获取或替换比赛库。

打开 `http://127.0.0.1:5173/#bp` 开始模拟。战队和图鉴可通过 `#teams` 和 `#heroes` 访问。浏览器按站点保存系列赛进度，切换主机名或端口时存档独立。

战队列表支持队名、拼音、首字母、英文简称和战队 ID 搜索。KPL 战队按发布库最近一届 KPL 常规联赛的参赛名单分组，组内按拼音和英文字母排列。其余战队按系列赛场次降序排列。选择对手时，场次表示两队的历史交手次数。

战绩按战队 ID 归属，逐局识别蓝红方。已核实并修正的赛程按修订后的局号和归属统计。仍有局号缺失、重复或赛果异常的系列赛标为「待核」，可查看详情，整场不计入统计。出场统计来自最终阵容，包含巅峰对决。禁用占比分母仅包括本队有可识别禁用记录的小局，禁用名单不代表实际操作顺序。

### 2. 开启本地 AI 辅助（可选）

另开终端，在仓库根目录启动本机后端。开发服务器将 `/api/ai/` 转发到本机 8000 端口。

```sh
uv run --locked uvicorn bpmind.api:app --host 127.0.0.1 --port 8000
```

打开 `http://127.0.0.1:5173/#ai`，开启「AI 辅助」总开关，再选择需要的功能。首次使用时总开关和三项功能均关闭。关闭总开关后，前端停止查询连接、咨询和自动分析，保留各项偏好与已保存的连接。要删除模型连接，可在总开关开启时点击「删除连接」。

#### 不连接模型也能查分路

打开「AI 辅助」里的「BP 咨询」，返回「BP 模拟」。普通局在咨询框输入以下内容，按 Enter 或点击发送。本地核对只把已确认的局面和查询条件发给本机后端，不加入后续模型对话。

- **双方分路**按蓝红方分别列出可能的空位。只计算已确认的选人，保留摇摆英雄的不同排法。
- **本手补位**按分路列出能填入空位的合法候选。每人只展示一种可行分路，缺少分路的候选单独计数。
- **双选补位**在第 6、8、18 手检查同一方案能同时容纳的两名英雄，排除互斥形态，显示组合总数和最多 5 组示例。输入 `双选补位 周瑜` 可在周瑜可选时查看全部可搭配的队友。试算不会替你确认选人。

例如蓝方第 18 手还缺中路和游走，双选中至少需要一名能走游走的英雄。即使两个候选都能单独补中路，两人都只能走中路时也不会被列成一组。这里仅检查图鉴分路，不判断战术强弱，也不改变禁选合法性。

#### 连接模型进行自由问答与自动分析

在页面顶部进入「AI 辅助」，选择 OpenAI（默认 `https://api.openai.com/v1`）或 OpenRouter（默认 `https://openrouter.ai/api/v1`），也可以填写自定义 OpenAI 兼容网关。填入模型 ID 和 API Key 后点击「**保存连接**」。保存前会发一次只读请求检测端点和凭证（不触发文本生成），通过后将配置存到当前用户的私有文件（macOS / Linux 权限 `0600`），随时可在同一页面删除。

在模拟台打开对应功能后，可以直接提问（如「本手还能选哪些游走英雄？」）并展开核对工具查询依据。也可以问「2026 年 KPL 夏季赛墨子走过哪些分路？」来查询发布库的历史出场统计。每手自动推荐与胜率估计合并为一次结构化模型调用。

后端按当前问题与回放范围选择只读工具。未开放工具时，直接请求模型回答。有工具可用时，通过 LangChain 的 `create_agent` 和 LangGraph 运行时管理查询，每次咨询最多查询一次。查询后关闭工具，合法清单由后端核对本次调用编号和示例英雄，再根据实际结果生成。回放限定的赛事和日期不能由模型扩大。

本手推荐和 BP 咨询可参考近期 KPL 的同队搭配、对方亮出英雄后的选人、双选组合和后续禁用。可以问「近期比赛里盾山常和谁搭配？」。网页按北京时间取当天之前 60 天内最近一届受支持的赛事。只用本地比赛库，样本不足时不向前扩大范围。禁选频率反映战队偏好，比赛服版本和实际克制效果仍需另行核实。可用[命令行查询](#3-校验本地-kpl-数据)复查样本、对照频率和示例小局。

#### 网页和 CLI 共用问答格式

`POST /api/ai/chat` 和 `uv run --locked python -m bpmind request.json --json` 接受相同的 JSON。可以从浏览器网络面板保存一次请求，保留其中的 `context`，按用途提供下列其余字段。

| 用途 | 和 `context` 同级的字段 | 模型连接 |
| --- | --- | --- |
| 双方分路 | `"check": "lineups"` | 无需 |
| 本手或双选补位 | `"check": "fit"` | 无需 |
| 连选首手指定英雄 | `"check": "fit", "heroId": "540"`，示例 ID 必须在本手合法池 | 无需 |
| 自由问答 | `"messages": [{"role":"user","content":"本手有哪些风险？"}]` | 使用已保存的连接 |

`check` 和 `messages` 不能混用。本地核对只返回 `reply`。CLI 运行这类查询时不会加载模型 SDK 或 Agent 框架。自由问答中独立提问「双方还缺哪些分路？」或「本手谁能补位？」也会在本机处理。

### 3. 校验本地 KPL 数据

[校验脚本](scripts/check_kpl.py)按[版本清单](data/kpl-release/kpl-release.json)核对本地 SQLite 文件的 SHA-256。文件缺失或摘要不匹配时，检查会报错并保留原文件。

以下命令先离线校验，再查询 2026 年 KPL 夏季赛的英雄分路和搭配。两项[只读查询](backend/bpmind/history/)默认使用项目内的比赛库。

```sh
python3 scripts/check_kpl.py
uv run --locked python -m bpmind.history hero-lanes --hero-name 墨子 --league-id 20260003
uv run --locked python -m bpmind.history bp-relations --hero 盾山 --start 2026-08-01 --before 2026-09-30 --league-id 20260003
```

#### 导出赛后 JSONL（可选）

校验本地 SQLite 后，用 Python 3.12 运行[导出脚本](scripts/export_jsonl.py)。脚本按清单校验输入，只读访问数据库，无需联网、模型或旧语料。

```sh
uv run --no-project --python 3.12 scripts/export_jsonl.py
```

默认写入 `data/exports/kpl-bpmind.jsonl`。可用 `--output` 指定其他 JSONL 路径。重复导出会保留相同文件，目标已有不同内容时停止。每局先输出一条 `result`，有禁选动作时再输出一条 `bp`。两者通过 `metadata.game_id` 关联，`sources` 仅收录库中可追溯的来源。导出件用于赛后检索，不能用整局文档模拟当时的决策。

### 4. 同步英雄图鉴（可选）

开发服务器优先读取 `frontend/public/hero-data/` 的本地图鉴，未同步时自动加载公开索引。静态构建始终使用公开索引和官网头像地址。同步和导出分别执行以下命令。

```sh
uv run --no-project --python 3.12 frontend/scripts/sync_heroes.py
uv run --no-project --python 3.12 frontend/scripts/sync_heroes.py --export-pages
```

同步会把原始快照保存在 `frontend/data/heroes/`，本地图鉴和头像保存在 `frontend/public/hero-data/`。导出时会核对对应快照的来源和摘要，写入 `frontend/pages/hero-data/catalog.json`。本地头像和抓取记录不随站点发布。

## 测试与构建

准备好比赛库和前端依赖后，从根目录运行以下命令。测试无需模型密钥。跨模块测试用一局合成的 20 手禁选核对前端模拟器、AI 请求和后端规则的手序、连选与形态限制。

```sh
python3 scripts/check_kpl.py
uv run --locked pytest -q backend/tests scripts/tests frontend/tests
npm --prefix frontend test
npm --prefix frontend run build
npm --prefix frontend run check:pages
npm --prefix frontend run preview
```

默认的 `uv run --locked pytest -q` 覆盖后端、数据库校验与语料导出。仅运行后端测试用 `uv run --locked pytest -q backend/tests`。跨端协议测试需另行指定 `frontend/tests` 并安装 Node.js。`uv` 会从 `backend/` 可编辑安装 `bpmind`，可直接在仓库根目录运行 CLI。前端测试使用合成样例，构建时才需要 SQLite。

`build` 将纯模拟器写入 `frontend/dist/`。运行 `preview` 后，默认在 `http://127.0.0.1:4173/#bp` 预览。公开版导航只有 BP 模拟、战队数据和英雄图鉴。访问旧链接 `#ai` 会回到 `#bp`。构建拒绝引入 `frontend/src/assistant/` 下的模块，`check:pages` 还会检查产物中的 AI 路由、接口、样式、资源范围及战队文件。

[持续集成](.github/workflows/test.yml)在主分支推送和拉取请求时运行。[Pages 工作流](.github/workflows/pages.yml)仅从 `main` 手动触发，依据站点路径设置 `--base`，检查通过后只上传 `frontend/dist/`。两个工作流都先校验运行环境中的本地比赛库。GitHub 托管的运行器默认没有这份文件，缺库时会停止，无法完成完整测试或部署。

## 数据与声明

- 前端开发和构建时通过 Node.js 内置的 SQLite 模块只读访问发布库。静态构建会生成战队目录和分队历史文件，浏览器按需加载。更新发布库后，静态站点需重新构建。
- 战队标识取自腾讯公开赛程的队标地址，按战队 ID 与名称匹配。缺少匹配或图片加载失败时显示盾牌。队标及商标归各自权利方所有。
- KPL 比赛数据由 KPL-Dataset 独立维护。应用使用指定版本的 SQLite，数据库、导出的语料和本地资源缓存不纳入 Git。模型密钥保存在仓库外部。
- 当前核验版按赛事归属年区分分路来源。2019、2020 赛季使用接口分路，保留重复与缺失。2021 赛季起沿用已审核的分路。分路标签用于复盘，无法证明整局实际走线。
- 王者荣耀与 KPL 相关游戏数据、英雄名称及美术素材归腾讯及相关权利方所有。KPL-BPMind 仅用于个人与团队的 BP 练习、复盘和研究。
