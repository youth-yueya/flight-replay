# 苍穹裁决（flight-replay）

> 面向「成电 BVR 空战挑战赛」的 2v2 超视距空战 Agent 本地复盘与进化平台。
> 把「回放复盘 → 版本对照 → 策略测评 → 平台对战 → 进化库 → 改进策略」串成一条可反复迭代的进化流水线。

## 核心亮点

- **进化库闭环（核心）**：每一条洞察都带来源、验证标准和参考代码，自动验证「胜率 ≥ 50% 即通过」，胜加权优先采纳、负降权、平中性，未验证排最后——让经验沉淀成可追溯、可复核的假设。
- **平台对战爬虫**：用 Playwright 读取平台登录态后直接调用平台接口，把真实对局的回放与日志增量同步回本地，不抓网页、不去重下载。
- **策略级 Elo 趋势**：把 Elo 分数关联到具体策略版本，看每个版本（如 CR8.1、CR8.4）的分数随对局涨跌，一眼看出哪版更强。
- **AI 驱动复盘**：接入 DeepSeek，负责源码差异分析、洞察提炼、改进代码生成和单场归因笔记。

## 功能模块

对局复盘 · 策略对照 · 策略测评 · 平台对战 · **进化库** · 改进策略 · 复盘笔记——七个模块串成闭环。完整的分模块介绍、进化库逻辑和 API 概览见 **[产品说明.md](产品说明.md)**。

## 技术栈

| 层 | 技术 |
|---|---|
| 前端 | React 19 + TypeScript + Vite（Canvas 态势图） |
| 后端 | FastAPI + SQLite，PyCharm 跑 `run.py`（默认端口 8765） |
| 大模型 | DeepSeek（源码分析、洞察提炼、改进生成、复盘笔记） |
| 评测引擎 | `bvr_env` + AFSIM mission（本地 A/B 对局） |

## 快速开始（Windows）

1. 安装 Python 3.12（含 `py.exe` 启动器）、Node.js 和 PyCharm。建议 Node.js 24 LTS。
2. 在项目根目录打开 PowerShell，执行 `powershell.exe -NoProfile -File .\setup.ps1`，看到 `Setup complete`。
3. 用 PyCharm 打开项目目录，解释器选 `.venv\Scripts\python.exe`，右键 `run.py` 选 **Run**。
4. 打开 [健康检查](http://127.0.0.1:8765/api/health)，`database`、`frontend` 都为 `ok` 后访问 [产品页面](http://127.0.0.1:8765/)。

如果 PowerShell 拒绝执行脚本，可逐条执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

只改页面时可启动 Vite 热更新：`npm.cmd --prefix frontend run dev`；交付前再 `npm.cmd --prefix frontend run build`。

## 首次配置

部分功能依赖本地配置和密钥，仓库只带 `.example` 模板，克隆后复制一份填成自己的值（真实值已被 `.gitignore` 忽略）。

- **DeepSeek API Key**：写入 `data/deepseek-api-key.txt`（单行），或设环境变量 `DEEPSEEK_API_KEY`。源码分析、洞察提炼、改进生成、复盘笔记都依赖它。
- **对手列表**：`data/opponents.example.json` 复制为 `data/opponents.json`，把每个对手的 `path` 改成本机对手 `player.py` 的绝对路径。
- **检查器**：`data/bvr_checker_config.example.json` 复制为 `data/bvr_checker_config.json`，`python` 指向本机 bvr-mission 虚拟环境的 python.exe。

平台对战同步工具在 `tools/platform_sync`，不属于主服务依赖，需要时按该目录下的说明单独配置（代理、登录等）。

## 调试与排障

| 看到的现象 | 先检查哪里 |
| --- | --- |
| 启动后立即退出 | 在 PyCharm 的 Run 窗口读最后一条错误；缺模块时核对解释器并重跑安装；端口占用时用 `run.py --port 8766`。 |
| 能打开 API，首页显示前端未构建 | 重新构建前端，确认生成 `frontend/dist/index.html` 和 `frontend/dist/assets`，再重启后端。 |
| 点导入后报错 | 浏览器开发者工具 **Network** 看 `POST /api/replays`；400 读响应错误行号，413 查文件大小，422 查表单字段，500 看异常堆栈。 |
| 导入成功但画面/时间轴异常 | 核对 `GET /api/replays/{id}` 响应，再查 `frontend/src/replay.ts` 的 `pointAt` 和 `TrackCanvas.tsx` 的播放时间。 |
| 笔记保存后刷新丢失 | 核对 `PATCH /api/replays/{id}/notes` 是否成功，再对照随后 GET 是否带回备注。 |

## 项目结构

```
backend/             FastAPI 接口、解析、进化库、Elo、平台同步逻辑
frontend/            React 前端（态势图、时间轴、各功能页）
tools/platform_sync/ 平台对战同步工具（Playwright + 平台 API）
tests/               后端测试
run.py               启动入口（默认端口 8765）
setup.ps1            一键安装脚本
产品说明.md          完整功能与进化库逻辑文档
```
