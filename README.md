# KPL-BPMind

《王者荣耀》KPL 禁选（BP）模拟与复盘工具。你可以在浏览器中演练系列赛、查看职业战队的禁选记录，也可以在本地开启 AI 辅助。

**[在线体验](https://terryf7.github.io/KPL-BPMind/)**

- **BP 模拟**　按《王者荣耀职业联赛（KPL）2026 赛事规则》第 6 节校验常规局 20 手禁选，支持全局 BP、巅峰对决和逐局回顾。
- **战队复盘**　按赛事、对手和日期筛选比赛，查看双方阵容、英雄禁选和蓝红方胜率。
- **英雄图鉴**　按名称、拼音或首字母搜索，结合职业和分路筛选英雄。

## 本地运行

推荐使用 Node.js 24 和 Python 3.12。前端启动和构建只用 Python 标准库准备比赛数据，无需启动后端。

```sh
git clone https://github.com/TerryF7/KPL-BPMind.git
cd KPL-BPMind
npm --prefix frontend ci
npm --prefix frontend run dev
```

首次启动或构建会从 GitHub 下载 [KPL-Dataset v0.2.1 精简版](https://github.com/TerryF7/KPL-Dataset/releases/tag/v0.2.1)（约 44 MiB）。[数据加载器](backend/bpmind/dataset.py)固定版本、大小和 SHA-256，后续复用校验通过的缓存。下载失败时，可将环境变量 `KPL_DATASET_PATH` 设为同版 `kpl-data.sqlite3` 的绝对路径。

打开终端显示的本地地址。系列赛进度保存在当前浏览器中。

### AI 辅助（仅限本地）

安装 uv 后，在项目根目录另开终端启动后端。

```sh
uv run --locked uvicorn bpmind.api:app --host 127.0.0.1 --port 8000
```

在「AI 辅助」中开启总开关和「BP 咨询」，回到模拟器输入 `双方分路` 或 `本手补位` 即可核对阵容，无需 API Key。

自由问答、本手推荐和胜率估计需要配置 OpenAI、OpenRouter 或兼容接口，相关请求会发送到所选服务。

### 导出赛后记录

在项目根目录运行 `python3 scripts/export_jsonl.py`，生成 `data/exports/kpl-bpmind.jsonl`。使用统一后的选手名。同轮双选保留手次范围，空 Ban 保留禁用位。已有内容不同的文件不会被覆盖，可用 `--output` 指定新路径。

## 测试与构建

在项目根目录运行以下命令。测试无需模型密钥。

```sh
uv run --locked pytest -q backend/tests scripts/tests frontend/tests
npm --prefix frontend test
npm --prefix frontend run build
npm --prefix frontend run check:pages
```

## 许可证

本项目的原创代码采用 [MIT 许可证](LICENSE)。第三方赛事记录、游戏素材和商标归各自权利方所有，不在本许可范围内。
