#requires -Version 5.1
<#
    重签助手：算剩余天数、提醒、自动打开 Sideloadly 并预载 ipa。

    用法:
      .\scripts\resign.ps1              # 看还剩几天，到点了就打开 Sideloadly
      .\scripts\resign.ps1 -MarkDone    # 签完之后跑这个，记录今天的日期
      .\scripts\resign.ps1 -Force       # 不管剩几天，直接打开
#>
param(
    [string]$Ipa        = 'D:\杂物间\ios-agent\artifacts\WebDriverAgentRunner-goios.ipa',
    [string]$Sideloadly = 'D:\sideloadly\sideloadly.exe',
    [string]$Marker     = 'D:\杂物间\ios-agent\.last-sign',
    [switch]$MarkDone,
    [switch]$Force
)

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'

if ($MarkDone) {
    (Get-Date).ToString('yyyy-MM-dd HH:mm') | Set-Content $Marker -Encoding UTF8
    Write-Host "已记录签名时间: $(Get-Content $Marker)" -ForegroundColor Green
    exit 0
}

# 免费账号的描述文件有效期
$LifeDays = 7

if (Test-Path $Marker) {
    $last = [datetime]::Parse((Get-Content $Marker))
    $left = $LifeDays - [math]::Floor(((Get-Date) - $last).TotalDays)
} else {
    $last = $null
    $left = 0
    Write-Host '没有签名记录（第一次用，或者还没跑过 -MarkDone）。' -ForegroundColor Yellow
}

if ($last) {
    Write-Host ("上次签名: {0}   剩余: {1} 天" -f $last.ToString('yyyy-MM-dd HH:mm'), [math]::Max($left, 0))
}

if (-not $Force -and $left -gt 1) {
    Write-Host '还不用重签。要强制现在签，加 -Force。' -ForegroundColor DarkGray
    exit 0
}

if ($left -le 1) { Write-Host '该重签了。' -ForegroundColor Yellow }

if (-not (Test-Path $Sideloadly)) { throw "找不到 Sideloadly: $Sideloadly" }
if (-not (Test-Path $Ipa)) { throw "找不到 ipa: $Ipa" }

Write-Host '正在以管理员身份打开 Sideloadly...' -ForegroundColor Cyan
# 把 ipa 作为参数传进去；如果不支持会自动打开空窗口，手动拖进去即可
Start-Process -FilePath $Sideloadly -ArgumentList "`"$Ipa`"" -Verb RunAs

Write-Host @"

接下来手动三步：
  1. 确认 Apple ID 已填好，点 Start
  2. 如果提示证书到上限，选 Yes 撤销旧证书
  3. 装完去手机 设置 → 通用 → VPN 与设备管理 → 信任

成功后回来跑：
  .\scripts\resign.ps1 -MarkDone

"@ -ForegroundColor Green
