<#
.SYNOPSIS
    一键初始化 pc_agent/config.json、配置 Windows 无窗口开机自启，并放行局域网 MCP Hub 防火墙端口。
.EXAMPLE
    .\pc_agent\install_autostart.ps1 -StartNow
    .\pc_agent\install_autostart.ps1 -PythonExe "C:\Python312\pythonw.exe" -StartNow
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
$logPath = Join-Path $agentDir "mcp_hub.log"
$vbsPath = Join-Path $agentDir "run_hidden.vbs"
$taskName = "ColoPlayXiaozhiMcpHub"

function Test-IsShimOrStubPath {
    param([string]$PathToCheck)
    if (-not $PathToCheck) { return $true }
    if ($PathToCheck -match '(?i)\\WindowsApps\\' -or $PathToCheck -match '(?i)\\mise\\shims\\' -or $PathToCheck -match '(?i)\\shims\\') {
        return $true
    }
    return $false
}

function Invoke-PythonRealPathProbe {
    param(
        [string]$CandidateExe,
        [string[]]$ExtraArgs = @()
    )
    if (-not $CandidateExe -or -not (Test-Path -LiteralPath $CandidateExe)) {
        return $null
    }
    $probeCode = "import os, sys; p = os.path.realpath(sys.executable); pw = os.path.join(os.path.dirname(p), 'pythonw.exe'); print(pw if os.path.exists(pw) else p)"
    try {
        $argsList = @()
        if ($ExtraArgs) { $argsList += $ExtraArgs }
        $argsList += @("-c", $probeCode)
        $out = & $CandidateExe @argsList 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) {
            return $null
        }
        $resolved = (($out | Select-Object -First 1) -as [string]).Trim()
        if ($resolved -and (Test-Path -LiteralPath $resolved) -and -not (Test-IsShimOrStubPath $resolved)) {
            return $resolved
        }
    } catch {
        return $null
    }
    return $null
}

function Resolve-RealPythonExe {
    param([string]$ExplicitExe)

    # 1. 若用户显式传入 -PythonExe
    if ($ExplicitExe) {
        if (-not (Test-Path -LiteralPath $ExplicitExe)) {
            throw "指定的 -PythonExe 不存在: $ExplicitExe"
        }
        $fullExplicit = (Resolve-Path -LiteralPath $ExplicitExe).Path
        # 若显式传入的是真实 pythonw.exe，直接校验非 shim/stub 后使用
        if (([IO.Path]::GetFileName($fullExplicit) -ieq "pythonw.exe") -and -not (Test-IsShimOrStubPath $fullExplicit)) {
            return $fullExplicit
        }
        $probed = Invoke-PythonRealPathProbe -CandidateExe $fullExplicit
        if ($probed) { return $probed }
        if (-not (Test-IsShimOrStubPath $fullExplicit)) {
            return $fullExplicit
        }
        throw "指定的 -PythonExe 是 shim 或 WindowsApps 假入口，无法通过 wscript 静默启动: $ExplicitExe"
    }

    # 2. 优先通过 PATH 中的 py -3 / python / python3 执行 probe 解析底层真实 pythonw.exe
    foreach ($spec in @(
        @{ Name = "py.exe"; Args = @("-3") },
        @{ Name = "python.exe"; Args = @() },
        @{ Name = "python3.exe"; Args = @() }
    )) {
        $cmd = Get-Command $spec.Name -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source) {
            $probed = Invoke-PythonRealPathProbe -CandidateExe $cmd.Source -ExtraArgs $spec.Args
            if ($probed) { return $probed }
        }
    }

    # 3. 兼容 mise 安装但未全局激活的场景：优先查询 `mise where python` 与 mise\installs\python
    $miseCmd = Get-Command "mise" -ErrorAction SilentlyContinue
    if ($miseCmd) {
        try {
            $miseDir = (& $miseCmd.Source where python 2>$null | Select-Object -First 1)
            if ($miseDir) {
                $miseDir = $miseDir.Trim()
                $misePy = Join-Path $miseDir "python.exe"
                $probed = Invoke-PythonRealPathProbe -CandidateExe $misePy
                if ($probed) { return $probed }
            }
        } catch {}
    }

    $miseInstalls = Join-Path $env:LOCALAPPDATA "mise\installs\python"
    if (Test-Path -LiteralPath $miseInstalls) {
        $dirs = Get-ChildItem -LiteralPath $miseInstalls -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending
        foreach ($d in $dirs) {
            $probed = Invoke-PythonRealPathProbe -CandidateExe (Join-Path $d.FullName "python.exe")
            if ($probed) { return $probed }
        }
    }

    # 4. 兜底扫描常见 Windows Python 安装目录
    $fallbackGlobs = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python*\python.exe"),
        "C:\Python*\python.exe",
        "C:\Program Files\Python*\python.exe"
    )
    foreach ($glob in $fallbackGlobs) {
        $hits = Get-Item -Path $glob -ErrorAction SilentlyContinue | Sort-Object FullName -Descending
        foreach ($h in $hits) {
            $probed = Invoke-PythonRealPathProbe -CandidateExe $h.FullName
            if ($probed) { return $probed }
        }
    }

    throw "未找到可用的真实 Python 3 解释器（已自动跳过 mise shim 与 WindowsApps 假入口）。请安装 Python 3 或通过 -PythonExe 指定真实 pythonw.exe / python.exe 路径。"
}

function Stop-ExistingMcpHubProcesses {
    param([int]$ListenPort = 18765)

    $targetPids = New-Object System.Collections.Generic.HashSet[int]
    $procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        ($_.Name -ieq "python.exe" -or $_.Name -ieq "pythonw.exe") -and
        $_.CommandLine -and
        ($_.CommandLine -match 'mcp_hub\.py' -or $_.CommandLine -match 'pc_power_agent\.py')
    }
    foreach ($p in $procs) {
        [void]$targetPids.Add([int]$p.ProcessId)
    }

    # 若旧进程由管理员权限启动，非管理员无法读取其 CommandLine，但可通过监听端口识别
    $listeners = Get-NetTCPConnection -LocalPort $ListenPort -State Listen -ErrorAction SilentlyContinue
    foreach ($l in $listeners) {
        $ownerPid = [int]$l.OwningProcess
        if ($ownerPid -gt 0) {
            $gp = Get-Process -Id $ownerPid -ErrorAction SilentlyContinue
            if ($gp -and ($gp.ProcessName -ieq "python" -or $gp.ProcessName -ieq "pythonw")) {
                [void]$targetPids.Add($ownerPid)
            }
        }
    }

    $stopped = 0
    $failedPids = @()
    foreach ($procId in $targetPids) {
        try {
            Stop-Process -Id $procId -Force -ErrorAction Stop
            $stopped++
        } catch {
            $failedPids += $procId
        }
    }
    if ($stopped -gt 0) {
        Write-Host "[OK] 已结束 $stopped 个旧的 mcp_hub 后台进程，准备干净重启..." -ForegroundColor Yellow
        Start-Sleep -Milliseconds 500
    }
    if ($failedPids.Count -gt 0) {
        $pidText = ($failedPids -join ", ")
        Write-Host "[错误] 无法结束正在占用端口 $ListenPort 的旧进程 (PID: $pidText)，该进程可能是以管理员权限启动的。" -ForegroundColor Red
        Write-Host "  请右键以「管理员身份运行」PowerShell 后再执行 .\pc_agent\install_autostart.ps1 -StartNow 完成干净重启。" -ForegroundColor Yellow
        return $false
    }
    return $true
}

# 1. 解析真实 Python 可执行路径（彻底绕开 mise shim 与 WindowsApps stub）
$PythonExe = Resolve-RealPythonExe -ExplicitExe $PythonExe
Write-Host "[OK] 已解析真实 Python 解释器: $PythonExe" -ForegroundColor Green

# 2. 生成或读取 config.json
if (-not (Test-Path -LiteralPath $configPath)) {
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

# 3. 写入无窗口启动包装器（使用真实底层 Python 路径）
$launcherVbs = @"
Option Explicit
Dim shell, cmd
Set shell = CreateObject("WScript.Shell")
cmd = """$PythonExe"" ""$hubScript"" --config ""$configPath"" --log-file ""$logPath"""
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

# 5. 配置仅限局域网的 Windows 防火墙规则（同时覆盖 Private 与 Public，严格限制 LocalSubnet）
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
$tcpRule = "ColoPlay Xiaozhi MCP Hub (LAN TCP $Port)"
$udpRule = "ColoPlay Xiaozhi MCP Discovery (LAN UDP $DiscoveryPort)"
if ($isAdmin) {
    Get-NetFirewallRule -DisplayName $tcpRule -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
    New-NetFirewallRule -DisplayName $tcpRule -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -RemoteAddress LocalSubnet -Profile Private,Public | Out-Null
    if ($DiscoveryPort -gt 0) {
        Get-NetFirewallRule -DisplayName $udpRule -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
        New-NetFirewallRule -DisplayName $udpRule -Direction Inbound -Action Allow -Protocol UDP -LocalPort $DiscoveryPort -RemoteAddress LocalSubnet -Profile Private,Public | Out-Null
    }
    Write-Host "[OK] 已添加仅限局域网的防火墙规则: TCP $Port / UDP $DiscoveryPort (Private,Public / LocalSubnet)" -ForegroundColor Green
} else {
    Write-Host "[提示] 当前非管理员权限，已跳过防火墙配置。若 COLO PLAY 无法连接本机，请以管理员身份运行 PowerShell 执行以下一键放行命令（仅限局域网 LocalSubnet）：" -ForegroundColor Yellow
    Write-Host "  New-NetFirewallRule -DisplayName '$tcpRule' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -RemoteAddress LocalSubnet -Profile Private,Public; New-NetFirewallRule -DisplayName '$udpRule' -Direction Inbound -Action Allow -Protocol UDP -LocalPort $DiscoveryPort -RemoteAddress LocalSubnet -Profile Private,Public" -ForegroundColor White
}

# 6. -StartNow：先温和结束旧进程，拉起无窗口后台服务，并轮询 /health 做真实健康检查
if ($StartNow) {
    if (-not (Stop-ExistingMcpHubProcesses -ListenPort $Port)) {
        exit 1
    }
    Start-Process -FilePath "wscript.exe" -ArgumentList "`"$vbsPath`""

    $healthUrl = "http://127.0.0.1:${Port}/health"
    $healthy = $false
    $deadline = (Get-Date).AddSeconds(5)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 250
        try {
            $resp = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 1 -ErrorAction Stop
            if ($resp.StatusCode -eq 200) {
                $healthy = $true
                break
            }
        } catch {}
    }

    if ($healthy) {
        Write-Host "[OK] 已在后台无窗口启动 mcp_hub.py（健康检查通过: $healthUrl）" -ForegroundColor Green
    } else {
        Write-Host "[错误] 后台启动 mcp_hub.py 后 5 秒内健康检查未通过 ($healthUrl)！" -ForegroundColor Red
        if (Test-Path -LiteralPath $logPath) {
            Write-Host "--- 最近日志 ($logPath) ---" -ForegroundColor Yellow
            Get-Content -Path $logPath -Tail 15 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  $_" }
        } else {
            Write-Host "  未生成日志文件 $logPath（可能是解释器启动失败或被安全软件拦截）。" -ForegroundColor Yellow
        }
        $consolePy = Join-Path (Split-Path -Parent $PythonExe) "python.exe"
        if (-not (Test-Path -LiteralPath $consolePy)) { $consolePy = $PythonExe }
        Write-Host "  请前台运行以下命令查看详细报错：" -ForegroundColor Yellow
        Write-Host "    & `"$consolePy`" `"$hubScript`" --config `"$configPath`"" -ForegroundColor White
        exit 1
    }
}

function Resolve-PhysicalLanIps {
    $virtualPattern = 'mihomo|clash|wintun|\btun\b|\btap\b|tailscale|vethernet|wsl|docker|hyper-v|vmware|virtualbox|loopback|zerotier|wireguard'
    $gwIfaces = New-Object System.Collections.Generic.HashSet[int]
    Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.NextHop -and $_.NextHop -ne '0.0.0.0' -and $_.NextHop -notlike '198.18.*' -and $_.NextHop -notlike '198.19.*') {
            [void]$gwIfaces.Add([int]$_.InterfaceIndex)
        }
    }

    $candidates = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object {
        $ip = $_.IPAddress
        $alias = $_.InterfaceAlias
        $ip -and
        $ip -notlike '127.*' -and
        $ip -notlike '169.254.*' -and
        $ip -notlike '198.18.*' -and
        $ip -notlike '198.19.*' -and
        $ip -notmatch '^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.' -and
        $_.PrefixOrigin -ne 'WellKnown' -and
        ($alias -notmatch $virtualPattern)
    } | ForEach-Object {
        $ip = $_.IPAddress
        $hasGw = $gwIfaces.Contains([int]$_.InterfaceIndex)
        $subRank = if ($ip -like '192.168.*') { 0 } elseif ($ip -like '10.*') { 1 } else { 2 }
        [PSCustomObject]@{
            Interface = $_.InterfaceAlias
            IPAddress = $ip
            HasGw     = $hasGw
            SortKey   = "{0}_{1}_{2}" -f ($(if ($hasGw) { 0 } else { 1 })), $subRank, $ip
        }
    } | Sort-Object SortKey

    return @($candidates)
}

$lanCandidates = Resolve-PhysicalLanIps
$lanIp = if ($lanCandidates.Count -gt 0) { $lanCandidates[0].IPAddress } else { "192.168.1.100" }

Write-Host ""
Write-Host "=== 无需重新编译 ROM！在 COLO PLAY 插件配置页填写以下信息即可 ===" -ForegroundColor Cyan
Write-Host "  MCP 服务地址 : http://${lanIp}:${Port}/mcp  (也支持在配置页一键自动发现)"
if ($lanCandidates.Count -gt 1) {
    $others = ($lanCandidates | Select-Object -Skip 1 | ForEach-Object { "$($_.Interface): http://$($_.IPAddress):${Port}/mcp" }) -join " | "
    Write-Host "  备用局域网地址: $others"
}
Write-Host "  认证密钥     : $($cfg.token)"
Write-Host "  脚本工作台   : http://127.0.0.1:${Port}/  (仅本机访问，支持 Python/Go/Node.js 可视化发布 MCP 工具)"
Write-Host "  扩展外部 MCP : 编辑 $configPath 中的 mcpServers 字段后重启或 POST /api/mcp/reload"
