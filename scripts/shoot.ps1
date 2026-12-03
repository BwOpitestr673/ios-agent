<#
    不开 WDA 直接截屏（排障用）。
    用法: .\scripts\shoot.ps1            # 存到 shots\时间戳.png
          .\scripts\shoot.ps1 -Open     # 截完直接打开
#>
param(
    [string]$Udid      = '00008101-000D29C41151003A',
    [string]$GoIosRoot = 'D:\tools\ios',
    [string]$OutFile,
    [switch]$Open
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$repo = Split-Path $PSScriptRoot -Parent
$ios = Join-Path $GoIosRoot 'ios.exe'
if (-not (Test-Path $ios)) { throw "找不到 go-ios: $ios" }

if (-not $OutFile) {
    $dir = Join-Path $repo 'shots'
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $OutFile = Join-Path $dir ("{0}.png" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
}

Push-Location $GoIosRoot
try {
    $null = & $ios screenshot --udid=$Udid --output=$OutFile 2>&1
    if (-not (Test-Path $OutFile)) {
        Write-Host '截图失败，尝试挂载开发者镜像...' -ForegroundColor Yellow
        & $ios image auto --udid=$Udid | Out-Null
        $null = & $ios screenshot --udid=$Udid --output=$OutFile 2>&1
    }
} finally {
    Pop-Location
}

if (Test-Path $OutFile) {
    $kb = [math]::Round((Get-Item $OutFile).Length / 1KB)
    Write-Host "已保存: $OutFile ($kb KB)" -ForegroundColor Green
    if ($Open) { Invoke-Item $OutFile }
} else {
    Write-Host '仍然失败：确认手机已解锁、USB 连接正常。' -ForegroundColor Red
    exit 1
}
