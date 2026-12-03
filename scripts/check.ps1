#requires -Version 5.1
<#
    环境自检。只读，不改任何东西。
    用法: .\scripts\check.ps1
#>
param(
    [string]$Udid       = '00008101-000D29C41151003A',
    [string]$GoIosRoot  = 'D:\tools\ios',
    [string]$SideRoot   = 'D:\sideloadly',
    [int]$Port          = 8100
)

$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$repo = Split-Path $PSScriptRoot -Parent
$rows = New-Object System.Collections.ArrayList

function Add-Row([string]$name, [string]$state, [string]$detail) {
    [void]$rows.Add([pscustomobject]@{ 检查项 = $name; 状态 = $state; 说明 = $detail })
}

function Test-Port([int]$p) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync('127.0.0.1', $p)
        if ($task.Wait(1500) -and $client.Connected) { return $true }
        return $false
    } catch { return $false } finally { $client.Dispose() }
}

# 1. go-ios
$ios = Join-Path $GoIosRoot 'ios.exe'
if (Test-Path $ios) {
    $v = (& $ios version 2>$null | Out-String).Trim() -split "`n" | Select-Object -First 1
    Add-Row 'go-ios' 'OK' $v
} else {
    Add-Row 'go-ios' '缺失' "找不到 $ios"
}

# 2. 设备
$deviceOk = $false
if (Test-Path $ios) {
    $raw = (& $ios list 2>$null | Out-String)
    $m = [regex]::Match($raw, '"deviceList":\s*\[(.*?)\]')
    if ($m.Success -and $m.Groups[1].Value -match $Udid) {
        $deviceOk = $true
        Add-Row '设备连接' 'OK' $Udid
    } else {
        Add-Row '设备连接' '未连接' '插线、解锁、点“信任”'
    }
}

# 3. 开发者镜像
if ($deviceOk) {
    $imgRaw = (& $ios image list 2>&1 | Out-String)
    if ($imgRaw -match 'signature') {
        Add-Row '开发者镜像' 'OK' '已挂载'
    } else {
        Add-Row '开发者镜像' '未挂载' '运行 ios image auto（手机需解锁）'
    }
}

# 4. pymobiledevice3
$pmd = Get-Command pymobiledevice3 -ErrorAction SilentlyContinue
if ($pmd) {
    Add-Row 'pymobiledevice3' 'OK' $pmd.Source
} else {
    Add-Row 'pymobiledevice3' '未安装' 'python -m pip install pymobiledevice3'
}

# 5. Sideloadly
$side = Join-Path $SideRoot 'sideloadly.exe'
if (Test-Path $side) {
    Add-Row 'Sideloadly' 'OK' $side
} else {
    Add-Row 'Sideloadly' '缺失' $SideRoot
}

# 6. WDA 端口
if (Test-Port $Port) {
    $status = ''
    try {
        $r = Invoke-RestMethod "http://127.0.0.1:$Port/status" -TimeoutSec 3
        $status = "ready=$($r.value.ready)  session=$($r.sessionId)"
    } catch { $status = '端口开着但 /status 无响应' }
    Add-Row "WDA :$Port" 'OK' $status
} else {
    Add-Row "WDA :$Port" '未启动' '运行 .\scripts\serve.ps1'
}

# 7. 已下载的 ipa
$ipa = Get-ChildItem (Join-Path $repo 'artifacts') -Filter *.ipa -ErrorAction SilentlyContinue |
       Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($ipa) {
    Add-Row '待签名 ipa' 'OK' ("{0}  ({1:N1} MB)" -f $ipa.Name, ($ipa.Length/1MB))
} else {
    Add-Row '待签名 ipa' '没有' '从 Actions 下载 artifact 放到 artifacts\'
}

$rows | Format-Table -AutoSize | Out-String -Width 200 | Write-Host

$bad = @($rows | Where-Object { $_.状态 -notin @('OK') })
if ($bad.Count -eq 0) {
    Write-Host '全部就绪。' -ForegroundColor Green
} else {
    Write-Host ("还有 {0} 项没就绪，按「说明」那列处理。" -f $bad.Count) -ForegroundColor Yellow
}
