# KPL-BPMind

面向《王者荣耀》KPL 的禁选（BP）模拟与复盘工具。选择两支战队，演练一场系列赛，或回看双方在职业赛场上的禁选记录。

**[在线体验](https://terryf7.github.io/KPL-BPMind/)**

- **BP 模拟**　按 [2026 年 KPL 赛事规则第 6 节](https://pvp.qq.com/web201706/newsdetail.shtml?tid=792782) 校验常规局 20 手禁选，支持全局 BP、巅峰对决和逐局回顾。双方可从 16 支 KPL 战队中选队，也可留空。
- **战队复盘**　可查全部参赛战队，按赛事、对手和日期筛选比赛，对比双方阵容、英雄禁选和蓝红方胜率。
- **英雄图鉴**　用英雄名、拼音或首字母搜索，按职业和分路筛选。图鉴与 BP 英雄池支持默认排序和 BP 率排序，后者按最近一届已结束赛事的普通局禁选率降序排列。
- **赛事分析**　按届查看蓝红方胜率、英雄禁选与搭配、全部参赛战队的战绩和选手英雄池。选手榜、战队名单和逐局阵容展示选手头像。
- **AI 辅助**　仅在本地开发模式下提供，支持分路核对、补位查询、赛事问答、BP 咨询、本手推荐和本地胜率预测。

[算法架构](docs/architecture.md)介绍 BP Agent 的工具调用、本手推荐、胜率预测和离线评估框架。样本划分、复算命令和测试方法见[离线评估](eval/README.md)。

## 本地运行

推荐使用 Node.js 24 和 Python 3.12。运行模拟器只需启动前端。首次生成赛事分析数据需要安装 uv。

```sh
git clone https://github.com/TerryF7/KPL-BPMind.git
cd KPL-BPMind
npm --prefix frontend ci
npm --prefix frontend run dev
```

打开终端显示的本地地址。系列赛进度保存在当前浏览器中。

### 比赛数据

原始比赛库缓存在 `.cache/kpl-dataset/`。赛事分析报告和赛后检索语料按需生成到 `data/`，均不纳入 Git。

首次启动或构建时，项目会自动下载 [KPL-Dataset v0.3.0](https://github.com/TerryF7/KPL-Dataset/releases/tag/v0.3.0) 的 `kpl-data.sqlite3`（约 71 MiB）。文件大小和 SHA-256 校验通过后，后续运行直接复用本地缓存。

如果下载失败，可将环境变量 `KPL_DATASET_PATH` 设为同版本 `kpl-data.sqlite3` 的绝对路径。运行 `python3 scripts/check_kpl.py` 可提前下载并校验数据。

### 启用 AI 辅助

安装 uv 后，在项目根目录另开终端启动后端。

```sh
uv run --locked --group analytics uvicorn bpmind.api:app --host 127.0.0.1 --port 8000
```

在「AI 辅助」中开启总开关和「BP 咨询」，回到模拟器输入 `双方分路` 或 `本手补位` 即可核对阵容，无需 API Key。

开启「胜率预测」后，普通局确认首名英雄时开始显示双方胜率。预测使用[本地 Python 模型](analytics/models/README.md)，无需 API Key。选定两支有历史记录的战队后会计入战队实力。当前没有指定首发五人的输入，预测仅供参考。巅峰对决和 GitHub Pages 不提供此功能。

自由问答和本手推荐需要配置 OpenAI、OpenRouter 或兼容接口。相关请求会发送到所选服务。

在「BP 咨询」里可以问「2026 年总蓝方一抢盾山后，红方常拿钟馗吗？」或「北京 WB 梓墨的英雄池有哪些？」。未指定赛事时默认查最近一届已结束赛事。展开「查看统计依据」可核对样本和统计范围。需要模型的赛事问答将本次工具结果交给所选模型筛选。混合提问中的本手建议使用单独的无工具请求。

已有本地统计时，可免密钥查询「2025 年夏季赛鲁班大师的一抢率是多少，本手还能禁哪些游走？」。助手分别列出一抢次数、可抢机会和当前合法名单。也可问「北京 WB 梓墨在 2025 年夏季赛普通局最常使用的三名英雄是谁？比较这些英雄在本届和上一届夏季赛的一抢率，并总结他的英雄池特点。」展开「执行轨迹」可查看步骤、依据与缺失项，等待时可取消提问。

查完「2025 年 KPL 夏季赛鲁班大师的一抢率」后，可以直接问「那上一届呢？」。助手会在 2024 年夏季赛重新查同一英雄。没有参照赛事或找不到更早一届时会提示补充范围。复盘数据不进入本手推荐或受时间限制的回放。

首次使用可先打开「赛事分析」生成基础统计。查询条件选择、赛段和校正表现需在仓库根目录运行 `uv run --locked --group analytics python -m analytics --draws 0` 生成全量报告。已有同版全量报告时直接复用。详见[查询范围与实验开关](analytics/README.md#本地助手)。

### 按赛事复盘

在「赛事分析」中选择赛事，点击列名排序，点击英雄、战队或选手名称查看详情。网页按需加载单届数据，无需启动后端。首次打开分析页或构建时，项目通过 uv 生成独立的网页统计快照，跳过模型拟合与重抽样。后续按数据版本、统计口径和网页格式复用。GitHub Pages 构建按届导出静态 JSON，无需 JSONL。

网页赛事分析覆盖数据集中的全部比赛，包括 2019 年赛事，共 33 届、2,906 场、11,269 局。战队和选手榜收录所有参赛队及其出场选手。缺少战队 ID 的队伍标为「仅本场」，不跨场合并。离线报告只为当赛季 KPL 战队和选手单独建模，可运行以下命令生成。

```sh
uv run --locked --group analytics python -m analytics --league 20260004
```

省略 `--league` 可处理全部赛事。结果写入 `data/analytics/`，包含 Markdown 摘要和可查询的 SQLite 表。统计口径、样本限制和查询示例见[赛事分析说明](analytics/README.md)。

### 导出赛后记录

```sh
python3 scripts/export_jsonl.py
```

默认输出到 `data/exports/kpl-bpmind.jsonl`。每局导出一条赛果记录和一条 BP 记录，使用统一后的选手名，保留同轮双选的手次范围和空 Ban 位。若目标文件已有不同内容，请用 `--output` 指定新路径。

## 测试与构建

在项目根目录运行以下命令。默认 Python 测试覆盖后端、数据脚本、模拟器跨端协议和赛事分析。前端构建同时检查应用、Vite 插件和测试的类型。测试无需模型密钥。

```sh
uv run --locked pytest -q
npm --prefix frontend test
npm --prefix frontend run build
npm --prefix frontend run check:pages
```

## 许可证

本项目的原创代码采用 [MIT 许可证](LICENSE)。第三方赛事记录、游戏素材和商标归各自权利方所有，不在本许可范围内。
