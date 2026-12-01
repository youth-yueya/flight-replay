# 苍穹裁决 BVR 对局复盘

本地 ACMI 工作台按 2v2 超视距对局记录设计。React、TypeScript 和 Canvas 前端支持红蓝态势图、飞机与导弹航迹、同步时间轴、导弹发射事件、飞机机动阶段、余弹状态、版本记录对照和复盘笔记。FastAPI 与 SQLite 保存原始 ACMI 和解析结果。

## Windows 从零安装

两位产品同学各自拿到同一版本的项目源码。源码需要带上 `backend`、`frontend`（含 `package-lock.json`）和根目录的启动、安装文件。每台电脑独立创建虚拟环境、构建页面和初始化 SQLite。

1. 安装 Python 3.12（含 Windows 的 `py.exe` 启动器）、Node.js 和 PyCharm。建议使用 Node.js 24 LTS。本次从零安装使用 Python 3.12.10 和 Node.js 24.16.0，首次安装依赖需要联网。
2. 在项目根目录打开 PowerShell，执行 `powershell.exe -NoProfile -File .\setup.ps1`。看到 `Setup complete` 后进入下一步。
3. 在 PyCharm 选择 **File → Open**，打开本项目目录。在项目解释器设置中选择已有环境 `.venv\Scripts\python.exe`，再右键项目根目录的 `run.py` 选择 **Run**。
4. 看到 Uvicorn 启动日志后，打开 [健康检查](http://127.0.0.1:8765/api/health)。返回 HTTP 200 且 `database`、`frontend` 都为 `ok` 时，再打开 [产品页面](http://127.0.0.1:8765/)。

如果 PowerShell 拒绝执行脚本，可以在项目根目录逐条执行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

只改页面时可以启动 Vite，浏览器直接显示修改。保持后端运行在默认端口 8765，在项目根目录运行 `npm.cmd --prefix frontend run dev`，打开终端显示的地址。交付前运行 `npm.cmd --prefix frontend run build`，再用 `run.py` 提供构建后的页面。

## 用 PyCharm 调试导入和回放

数据从浏览器的选择文件窗口发出，经 `POST /api/replays` 进入 FastAPI。后端解析文本，在 SQLite 中保存原始文件和回放 JSON。页面再从 API 请求回放 JSON，用时间轴驱动画布。

| 看到的现象 | 先检查哪里 |
| --- | --- |
| 启动后立即退出 | 在 PyCharm 的 Run 窗口读最后一条错误。缺少模块时核对解释器路径并重跑安装。端口占用时先停止上一次运行，也可以给 `run.py` 添加参数 `--port 8766`，浏览器同步改为 8766。 |
| 能打开 API，首页显示前端未构建 | 重新执行前端构建，确认生成了 `frontend/dist/index.html` 和 `frontend/dist/assets`，再重启后端。 |
| 点导入后报错 | 打开浏览器开发者工具 **Network**，选中 `POST /api/replays`。400 先读响应中的错误行号，413 检查文件大小，422 检查表单字段，500 查看 PyCharm 的异常堆栈。 |
| 导入成功但画面或时间轴异常 | 在 Network 核对 `GET /api/replays/{id}` 的响应，再检查 `frontend/src/replay.ts` 里的 `pointAt` 和 `TrackCanvas.tsx` 中传入的播放时间。 |
| 笔记保存后刷新丢失 | 核对 `PATCH /api/replays/{id}/notes` 是否成功，再对照随后的 GET 响应是否带回同一条记录的备注。 |

第一次练断点可以用一份已知有效的文本 ACMI。在 `backend/app.py` 的 `import_replay` 中读取文件的那一行设断点，右键 `run.py` 选择 **Debug**。从页面上传文件后，先看 `file.filename` 和读入的字节数，再在 `backend/acmi.py` 的 `parse_replay` 入口设断点，观察它如何把文本转换为对象和采样点。浏览器会等到程序继续执行才收到响应。也可在 [API 文档](http://127.0.0.1:8765/docs) 单独验证接口。

## 两人交叉验收

- 后端同学验证健康检查、一次有效导入和一次无效导入，并核对备注重启后仍可读取。记录运行命令、代码版本和日志。
- 前端同学按同一份记录依次验证选择、播放、暂停、拖动、事件点击定位，并保存一张能看见时间轴和对应画面的截图。
- 两位同学分别从干净的源码目录走一遍安装。正式演示前按实施方案的 5 分钟上限计时，记录样例来源、操作结果和实际用时。

## 导入对局

点击「导入 ACMI」，选取 Tacview 文本 ACMI 2.x 文件并填写对局名称和策略版本。解析器兼容 Tacview 对象的附加属性，读取 T 的位置和姿态分量，并识别 Aircraft、Missile、Navaid 对象，以及 Coalition、CallSign、Speed、MissileCount、Launcher、Target、MissileToTargetDistance、ManeuverType 和 ManeuverPhase。

时间线中的发射事件由导弹对象首次出现生成，机动事件由飞机的 ManeuverType 变化生成。航迹结束事件按对象最后一次状态记录生成，不将中断记录自动判定为击落。单份文件上限为 15 MB、64 个对象和 100,000 个状态点。原始文件、解析结果和复盘笔记保存在 data/replays.sqlite3。

## 版本对照与备注

导入同一测试条件下的不同策略版本后，使用「版本对照」查看记录时长、飞机与导弹对象数、机动变化数和末段仍有位置数据的飞机数。对局笔记支持编辑后保存到本地数据库。

「版本对照 → Elo 趋势」可下载 CSV 模板并导入逐局评分。使用 UTF-8 CSV，每行填写版本 `version`、对局编号 `match_id`、该版本的计分局序号 `match_no` 和赛后分数 `elo_after`。赛前分数 `elo_before` 可留空。缺少赛前分数时，只有紧邻的上一局分数可用来计算涨跌。

同一版本的对局编号和计分局序号分别唯一。重复提交相同数据会计入重复，冲突或无效的行会列出原因。评分保存在本地 SQLite，可通过 `GET /api/elo/history` 查询，或用 `POST /api/elo/import` 上传表单字段 `file`。曲线的数据来自导入的逐局评分。

后端解析器位于 backend/acmi.py，API 和数据库逻辑位于 backend/app.py。前端入口位于 frontend/src/main.tsx，Canvas 态势图位于 frontend/src/TrackCanvas.tsx。

## 首次配置

部分功能依赖本地配置和密钥，仓库只附带 `.example` 模板，克隆后按需复制并填成自己的值（真实值已被 `.gitignore` 忽略，不会提交）。

- DeepSeek API Key：后端从 `data/deepseek-api-key.txt` 读取，也支持环境变量 `DEEPSEEK_API_KEY`。把 key 单行写进 `data/deepseek-api-key.txt` 即可，源码分析、洞察提炼、改进生成、复盘笔记等 AI 功能都依赖它。
- 对手列表：把 `data/opponents.example.json` 复制为 `data/opponents.json`，将每个对手的 `path` 改成本机对手 `player.py` 的绝对路径。
- 检查器：把 `data/bvr_checker_config.example.json` 复制为 `data/bvr_checker_config.json`，`python` 指向本机 bvr-mission 虚拟环境里的 python.exe。

平台对战同步工具在 `tools/platform_sync`，用 Playwright 读取平台登录态后直接调用平台接口，把对局回放与日志增量同步回本地。它不属于主服务依赖，需要时再按该目录下的说明单独配置（代理、登录等）。
