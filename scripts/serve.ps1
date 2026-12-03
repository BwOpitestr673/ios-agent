<#
    启动链路：挂开发者镜像 -> 拉起 WDA -> 转发 8100 端口。
    用法: .\scripts\serve.ps1 -BundleId com.xxx.WebDriverAgentRunner

    注意：手机重启后必须重新跑一次（DDI 是会话级的）。
#>
param(
    [string]$Udid      = '00008101-000D29C41151003A',
    [string]$BundleId  = 'com.facebook.WebDriverAgentRunner.xctrunner',
    [string]$GoIosRoot = 'D:\tools\ios',
    [int]$Port         = 8100,
    [int]$TimeoutSec   = 90
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$repo = Split-Path $PSScriptRoot -Parent
$ios  = Join-Path $GoIosRoot 'ios.exe'
$logs = Join-Path $repo 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null

if (-not (Test-Path $ios)) { throw "找不到 go-ios: $ios" }

# go-ios 把开发者镜像下载到“当前目录\devimages”，所以固定在这里执行
Push-Location $GoIosRoot
try {
    Write-Host '[1/3] 挂载开发者镜像...' -ForegroundColor Cyan
    & $ios image auto --udid=$Udid | Out-Host

    Write-Host '[2/3] 拉起 WebDriverAgent...' -ForegroundColor Cyan
    $wdaArgs = @(
        'runwda'
        "--udid=$Udid"
        "--bundleid=$BundleId"
        "--testrunnerbundleid=$BundleId"
        '--xctestconfig=WebDriverAgentRunner.xctest'
    )
    $wda = Start-Process -FilePath $ios -ArgumentList $wdaArgs -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logs 'wda.log') `
        -RedirectStandardError  (Join-Path $logs 'wda.err')
    Write-Host "      pid=$($wda.Id)  日志: $logs\wda.log"

    Write-Host "[3/3] 转发端口 $Port ..." -ForegroundColor Cyan
    $fwd = Start-Process -FilePath $ios -ArgumentList @('forward', "$Port", "$Port", "--udid=$Udid") `
        -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logs 'forward.log') `
        -RedirectStandardError  (Join-Path $logs 'forward.err')
    Write-Host "      pid=$($fwd.Id)"
} finally {
    Pop-Location
}

Write-Host "等待 WDA 就绪（最多 $TimeoutSec 秒）..." -ForegroundColor Cyan
$deadline = (Get-Date).AddSeconds($TimeoutSec)
$ok = $false
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 2
    try {
        $r = Invoke-RestMethod "http://127.0.0.1:$Port/status" -TimeoutSec 2
        if ($r.value.ready) { $ok = $true; break }
    } catch { }
    if ($wda.HasExited) { break }
}

if ($ok) {
    Write-Host ''
    Write-Host "WDA 就绪: http://127.0.0.1:$Port" -ForegroundColor Green
    Write-Host "会话状态: $($r.value.state)" -ForegroundColor Green
    Write-Host ''
    Write-Host "停止: Stop-Process -Id $($wda.Id),$($fwd.Id)" -ForegroundColor DarkGray
} else {
    Write-Host ''
    Write-Host 'WDA 没起来。常见原因：' -ForegroundColor Yellow
    Write-Host '  1. bundle id 不对 -> ios apps 查实际 id'
    Write-Host '  2. 签名过期 -> 重新 Sideloadly'
    Write-Host '  3. 手机锁屏 -> 解锁后重跑'
    Write-Host "  日志: $logs\wda.log / wda.err"
}
