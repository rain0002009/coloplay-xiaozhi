<#
.SYNOPSIS
    一键初始化 pc_agent/config.json、配置 Windows 无窗口开机自启，并放行局域网 MCP Hub 防火墙端口。
.EXAMPLE
    .\pc_agent\install_autostart.ps1 -StartNow
#>
[CmdletBinding()]
param(
    [int]$Port = 18765,
    [int]$DiscoveryPort = 18767,
    [int]$DefaultDelay = 5,
    [string]$PythonExe = "",
    [switch]$StartNow
)

$ErrorActionPreference = "Stop"
$agentDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$configPath = Join-Path $agentDir "config.json"
$hubScript = Join-Path $agentDir "mcp_hub.py"
$vbsPath = Join-Path $agentDir "run_hidden.vbs"
$taskName = "ColoPlayXiaozhiMcpHub"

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
        discovery_port        = $DiscoveryPort
        token                 = $token
        default_delay_seconds = $DefaultDelay
        lan_only              = $true
        dry_run               = $false
        builtin_tools         = [ordered]@{
            power_control = [ordered]@{ enabled = $true }
        }
        mcpServers            = [ordered]@{}
    }
    $cfg | ConvertTo-Json -Depth 6 | Set-Content -Path $configPath -Encoding UTF8
    Write-Host "[OK] 已生成新配置文件: $configPath" -ForegroundColor Green
} else {
    $cfg = Get-Content -Path $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($cfg.port) { $Port = [int]$cfg.port }
    if ($cfg.discovery_port) { $DiscoveryPort = [int]$cfg.discovery_port }
    Write-Host "[OK] 保留现有配置文件: $configPath" -ForegroundColor Cyan
}

# 3. 写入无窗口启动包装器
$launcherVbs = @"
Option Explicit
Dim shell, cmd
Set shell = CreateObject("WScript.Shell")
cmd = """$PythonExe"" ""$hubScript"" --config ""$configPath"" --log-file ""$(Join-Path $agentDir 'mcp_hub.log')"""
shell.Run cmd, 0, False
"@
Set-Content -Path $vbsPath -Value $launcherVbs -Encoding ASCII

# 4. 配置当前用户登录无窗口自启
try {
    $action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "`"$vbsPath`""
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 3650)
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Write-Host "[OK] 已注册开机自启计划任务: $taskName (无窗口)" -ForegroundColor Green
} catch {
    $startupDir = [Environment]::GetFolderPath("Startup")
    $startupVbs = Join-Path $startupDir "$taskName.vbs"
    Copy-Item -Path $vbsPath -Destination $startupVbs -Force
    Write-Host "[OK] 已写入用户启动目录自启脚本: $startupVbs (无窗口)" -ForegroundColor Green
}

# 5. 配置仅限局域网的 Windows 防火墙规则（TCP MCP 端口 + UDP 发现端口）
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if ($isAdmin) {
    $tcpRule = "ColoPlay Xiaozhi MCP Hub (LAN TCP $Port)"
    Get-NetFirewallRule -DisplayName $tcpRule -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
    New-NetFirewallRule -DisplayName $tcpRule -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -RemoteAddress LocalSubnet -Profile Private | Out-Null
    if ($DiscoveryPort -gt 0) {
        $udpRule = "ColoPlay Xiaozhi MCP Discovery (LAN UDP $DiscoveryPort)"
        Get-NetFirewallRule -DisplayName $udpRule -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
        New-NetFirewallRule -DisplayName $udpRule -Direction Inbound -Action Allow -Protocol UDP -LocalPort $DiscoveryPort -RemoteAddress LocalSubnet -Profile Private | Out-Null
    }
    Write-Host "[OK] 已添加仅限局域网的防火墙规则: TCP $Port / UDP $DiscoveryPort (Private / LocalSubnet)" -ForegroundColor Green
} else {
    Write-Host "[提示] 非管理员权限跳过防火墙配置。如局域网设备无法连接，请以管理员权限放行 TCP $Port 与 UDP $DiscoveryPort (仅 LocalSubnet)。" -ForegroundColor Yellow
}

if ($StartNow) {
    Start-Process -FilePath "wscript.exe" -ArgumentList "`"$vbsPath`""
    Write-Host "[OK] 已在后台无窗口启动 mcp_hub.py" -ForegroundColor Green
}

$lanIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" -and $_.PrefixOrigin -ne "WellKnown" } |
    Select-Object -First 1 -ExpandProperty IPAddress)
if (-not $lanIp) { $lanIp = "192.168.1.100" }

Write-Host ""
Write-Host "=== 无需重新编译 ROM！在 COLO PLAY 插件配置页填写以下信息即可 ===" -ForegroundColor Cyan
Write-Host "  MCP 服务地址 : http://${lanIp}:${Port}/mcp  (也支持在配置页一键自动发现)"
Write-Host "  认证密钥     : $($cfg.token)"
Write-Host "  脚本工作台   : http://127.0.0.1:${Port}/  (仅本机访问，支持 Python/Go/Node.js 可视化发布 MCP 工具)"
Write-Host "  扩展外部 MCP : 编辑 $configPath 中的 mcpServers 字段后重启或 POST /api/mcp/reload"
