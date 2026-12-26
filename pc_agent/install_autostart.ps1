<#
.SYNOPSIS
    一键初始化 pc_agent/config.json、配置 Windows 无窗口开机自启，并放行局域网防火墙端口。
.EXAMPLE
    .\pc_agent\install_autostart.ps1
    .\pc_agent\install_autostart.ps1 -Port 18765 -StartNow
#>
[CmdletBinding()]
param(
    [int]$Port = 18765,
    [int]$DefaultDelay = 5,
    [string]$PythonExe = "",
    [switch]$StartNow
)

$ErrorActionPreference = "Stop"
$agentDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$configPath = Join-Path $agentDir "config.json"
$agentScript = Join-Path $agentDir "pc_power_agent.py"
$vbsPath = Join-Path $agentDir "run_hidden.vbs"
$taskName = "ColoPlayXiaozhiPowerAgent"

# 1. 查找 Python（优先 pythonw.exe 以便无窗口运行）
if (-not $PythonExe) {
    foreach ($candidate in @("pythonw.exe", "python.exe", "py.exe")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($cmd) {
            $PythonExe = $cmd.Source
            break
        }
    }
}
if (-not $PythonExe) {
    throw "未找到 Python 3。请先安装 Python 3（或通过 -PythonExe 指定路径）。"
}

# 2. 生成或读取 config.json
if (-not (Test-Path $configPath)) {
    $bytes = New-Object byte[] 24
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $token = [Convert]::ToBase64String($bytes).Replace("+", "-").Replace("/", "_").TrimEnd("=")
    $cfg = [ordered]@{
        host                  = "0.0.0.0"
        port                  = $Port
        token                 = $token
        default_delay_seconds = $DefaultDelay
        lan_only              = $true
        dry_run               = $false
    }
    $cfg | ConvertTo-Json -Depth 4 | Set-Content -Path $configPath -Encoding UTF8
    Write-Host "[OK] 已生成新配置文件: $configPath" -ForegroundColor Green
} else {
    $cfg = Get-Content -Path $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $Port = [int]$cfg.port
    Write-Host "[OK] 保留现有配置文件: $configPath" -ForegroundColor Cyan
}

# 3. 写入无窗口启动包装器（固定解析到的 Python 路径）
$launcherVbs = @"
Option Explicit
Dim shell, cmd
Set shell = CreateObject("WScript.Shell")
cmd = """$PythonExe"" ""$agentScript"" --config ""$configPath"" --log-file ""$(Join-Path $agentDir 'pc_power_agent.log')"""
shell.Run cmd, 0, False
"@
Set-Content -Path $vbsPath -Value $launcherVbs -Encoding ASCII

# 4. 配置当前用户登录无窗口自启（优先任务计划程序，无权限时回落 Startup 文件夹）
$registeredTask = $false
try {
    $action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "`"$vbsPath`""
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 3650)
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    $registeredTask = $true
    Write-Host "[OK] 已注册开机自启计划任务: $taskName (无窗口)" -ForegroundColor Green
} catch {
    $startupDir = [Environment]::GetFolderPath("Startup")
    $startupVbs = Join-Path $startupDir "$taskName.vbs"
    Copy-Item -Path $vbsPath -Destination $startupVbs -Force
    Write-Host "[OK] 已写入用户启动目录自启脚本: $startupVbs (无窗口)" -ForegroundColor Green
}

# 5. 配置 Windows 防火墙（仅限局域网 LocalSubnet 入站）
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if ($isAdmin) {
    $ruleName = "ColoPlay Xiaozhi PC Power Agent (LAN TCP $Port)"
    Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
    New-NetFirewallRule `
        -DisplayName $ruleName `
        -Direction Inbound `
        -Action Allow `
        -Protocol TCP `
        -LocalPort $Port `
        -RemoteAddress LocalSubnet `
        -Profile Private | Out-Null
    Write-Host "[OK] 已添加仅限局域网的防火墙放行规则: TCP $Port (Private / LocalSubnet)" -ForegroundColor Green
} else {
    Write-Host "[提示] 当前非管理员权限，如需放行局域网入站请以管理员身份运行:" -ForegroundColor Yellow
    Write-Host "  New-NetFirewallRule -DisplayName 'ColoPlay Xiaozhi PC Power Agent' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -RemoteAddress LocalSubnet -Profile Private"
}

if ($StartNow) {
    Start-Process -FilePath "wscript.exe" -ArgumentList "`"$vbsPath`""
    Write-Host "[OK] 已在后台无窗口启动 pc_power_agent.py" -ForegroundColor Green
}

# 6. 探测局域网 IP 并输出 plugin/src/config.lua 配置片段
$lanIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" -and $_.PrefixOrigin -ne "WellKnown" } |
    Select-Object -First 1 -ExpandProperty IPAddress)
if (-not $lanIp) { $lanIp = "192.168.1.100" }

Write-Host ""
Write-Host "=== 请将以下配置填入 plugin/src/config.lua 后再编译 .rom ===" -ForegroundColor Cyan
Write-Host "    pc_host = `"$lanIp`","
Write-Host "    pc_port = $Port,"
Write-Host "    pc_token = `"$($cfg.token)`","
Write-Host "    pc_shutdown_delay = $($cfg.default_delay_seconds),"
