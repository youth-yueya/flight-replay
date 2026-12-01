<#
BVR ELO 平台对战资料同步 - PowerShell 一键入口

用法（在项目根目录 D:\bvrprogram 下执行）：
  .\scripts\platform_sync\run.ps1 login                  # 首次登录（弹窗手动输入账号密码）
  .\scripts\platform_sync\run.ps1 recon                  # 接口探测（诊断）
  .\scripts\platform_sync\run.ps1 list                   # 列出匹配对局（不下载）
  .\scripts\platform_sync\run.ps1 sync -Limit 2          # 小规模验证
  .\scripts\platform_sync\run.ps1 sync                   # 增量下载全部
  .\scripts\platform_sync\run.ps1 sync -Losses           # 只下载我方败局
  .\scripts\platform_sync\run.ps1 sync -Draws            # 只下载平局
  .\scripts\platform_sync\run.ps1 sync -MatchId 445,446  # 指定对局
  .\scripts\platform_sync\run.ps1 sync -Player CR7,CR7.2 # 按 Player 精确筛选
  .\scripts\platform_sync\run.ps1 sync -ExcludeSelfPlay  # 排除己方自战
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet("login", "recon", "list", "sync")]
    [string]$Command = "sync",

    [string[]]$Player = @(),
    [switch]$Losses,
    [switch]$Draws,
    [switch]$ExcludeSelfPlay,
    [int[]]$MatchId = @(),
    [int]$Limit = 0,
    [double]$Interval = 0,
    [switch]$ListOnly,
    [switch]$RetryLogs,
    [switch]$Headed
)

$ErrorActionPreference = "Stop"
try { chcp 65001 | Out-Null } catch {}
$env:PYTHONIOENCODING = "utf-8"
$env:PLAYWRIGHT_BROWSERS_PATH = "D:\bvrprogram\.playwright-browsers"

$python = "C:\Users\youth\AppData\Local\Programs\Python\Python312\python.exe"
if (-not (Test-Path $python)) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $cmd) {
        Write-Host "未找到 python，请先安装 Python 3.10+ 并加入 PATH。" -ForegroundColor Red
        exit 1
    }
    $python = $cmd.Source
}
$script = Join-Path $PSScriptRoot "platform_sync.py"

$argsList = @($script, $Command)
if ($Command -eq "sync" -and $ListOnly) { $argsList += "--list-only" }
if ($Command -eq "sync" -and $RetryLogs) { $argsList += "--retry-logs" }
if ($Player.Count -gt 0) { $argsList += @("--player") + $Player }
if ($Losses) { $argsList += "--only-losses" }
if ($Draws) { $argsList += "--only-draws" }
if ($ExcludeSelfPlay) { $argsList += "--exclude-self-play" }
if ($MatchId.Count -gt 0) { $argsList += @("--match-id") + ($MatchId | ForEach-Object { "$_" }) }
if ($Limit -gt 0) { $argsList += @("--limit", "$Limit") }
if ($Interval -gt 0) { $argsList += @("--interval", "$Interval") }
if ($Headed) { $argsList += "--headed" }

& $python @argsList
exit $LASTEXITCODE
