# BVR ELO 平台对战资料同步

只读工具：列出平台对战记录，增量下载 ACMI 回放与评估日志，写入
`D:\bvrprogram\platform_replays\`。不会创建对局、上传 Player 或修改平台数据。

## 目录

```
scripts/platform_sync/
  platform_sync.py    主程序（Python + Playwright）
  run.ps1             PowerShell 一键入口
  登录.bat            双击即可登录（等价于 run.ps1 login）
  config.json         配置（代理、队伍名、下载目录、请求间隔）
  browser_profile/    浏览器会话（含登录态，已在 .gitignore，勿外传）
  state/recon/        接口探测原始数据（诊断用）
```

依赖：Python 3.10+ 与 Playwright（本机已安装：`playwright 1.64.1`，浏览器已缓存在 C 盘）。
如换机器需要重装，为避免占用 C 盘可先设置：

```powershell
$env:PLAYWRIGHT_BROWSERS_PATH = "D:\bvrprogram\.playwright-browsers"
python -m playwright install chromium
```

## 首次登录（只需一次）

```powershell
cd D:\bvrprogram
.\scripts\platform_sync\run.ps1 login
```

按提示在弹出的浏览器里输入管理员发放的账号密码。登录成功后窗口自动关闭，
会话保存在 `browser_profile/`。也可直接双击 `登录.bat`。

> 登录态通常能保持较久；出现「登录已过期」提示时重新执行上面的 login 即可。

## 列出记录（不下载）

```powershell
.\scripts\platform_sync\run.ps1 list
```

输出每场对局的 ID、时间、双方、结果、幅度、我方阵营、胜/负/平/自战、已有状态，
并给出「预计需要下载」的数量。

## 增量下载

```powershell
# 先小规模验证
.\scripts\platform_sync\run.ps1 sync -Limit 2

# 确认无误后下载全部（重复运行只补新增/此前失败的部分）
.\scripts\platform_sync\run.ps1 sync
```

默认收集红方或蓝方属于「第二组」的全部对局（含 CR7、CR7.2 及后续版本，
按队伍成员和配置的玩家名前缀 `CR7` 判定）。请求间隔默认 1 秒、单并发，
遇限流自动退避重试；登录过期会明确提示重新登录。

## 常用筛选

```powershell
.\scripts\platform_sync\run.ps1 sync -Losses           # 只下载我方败局
.\scripts\platform_sync\run.ps1 sync -Draws            # 只下载平局
.\scripts\platform_sync\run.ps1 sync -MatchId 445,446  # 指定对局 ID
.\scripts\platform_sync\run.ps1 sync -Player CR7       # 按 Player 精确筛选
.\scripts\platform_sync\run.ps1 sync -ExcludeSelfPlay  # 排除双方都是我队的自战
.\scripts\platform_sync\run.ps1 sync -ListOnly         # 只列不下载
.\scripts\platform_sync\run.ps1 sync -RetryLogs        # 重试此前无权限的日志
```

## 输出结构

```
platform_replays/
  match_445/
    replay.acmi
    metadata.json
  shared_logs/
    eval_123/
      evaluation.json
      <日志文件>
  index.json          全部已同步对局的汇总
  index.csv           同上（Excel 可直接打开）
  download_errors.log 失败记录（每次运行追加）
```

`metadata.json` 记录对局双方与队伍、我方阵营、`self_play` 标记、比分、平台结果与
`outcome`、我方视角胜/负/平、ELO 前后值、时长、对局时间、评估任务 ID、日志关联路径、
文件 SHA256、下载时间与来源接口。原始 API 行保存在 `platform_row` 字段，便于后续分析。

- 日志属于评估任务（可能被多场对局共享），统一放在 `shared_logs/eval_<id>/`，
  各场 `metadata.json` 记录关联目录。
- **日志权限**：平台日志接口 `GET /api/evaluation/{id}/k8s-debug` 目前对
  `player` 角色返回 403。此时 `metadata.json` 的 `logs.status` 记为
  `unavailable` 并写明原因，回放仍正常下载；`status` 为 `partial`。
  若之后拿到管理员账号或权限放开，用
  `.\scripts\platform_sync\run.ps1 sync -RetryLogs` 重新补抓日志（会复用已下载的回放）。
- 无日志 / 无权限 / 无回放时，`metadata.json` 标记原因并继续处理其他对局。
- 回放做 ACMI 格式校验（gzip/text 头），登录页或错误 HTML 不会被当作回放保存。
- 同一场重复运行不会重复下载，也不会覆盖根目录下已有的旧 ACMI 文件。

## 常见问题

- **登录已过期**：重新运行 `run.ps1 login`。
- **连不上平台 / 超时**：平台走本机代理，默认 `http://127.0.0.1:7897`（Clash Verge）。
  代理端口变化时改 `config.json` 的 `proxy` 字段，或运行时加 `--proxy`。
- **改下载目录/队伍名**：编辑 `config.json`，或用 `--download-root`、`--team` 覆盖。
- **安全**：`browser_profile/` 与 `state/` 含登录态/调试数据，已在 `.gitignore` 中，
  不要提交或外发；工具不会在终端输出 token。
