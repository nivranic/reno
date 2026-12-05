#Requires -Version 7.0
<#
.SYNOPSIS
  Install the local Windows bridge for the DSH Remote Mac plugin.

.DESCRIPTION
  Copies remote_mac_bridge.py and lan_identity.py to %LOCALAPPDATA%\RemoteMac\bridge, writes
  %LOCALAPPDATA%\RemoteMac\bridge.json, and registers a per-user logon task.
  The task starts the bridge, which owns reno (127.0.0.1:8765) and an ssh
  tunnel with both -L 8766 and -R 8765.

  Run from a normal PowerShell 7 prompt. This is a per-user task and does not
  require elevation. Use -Uninstall to remove the task and the installed copy.

.PARAMETER Target
  SSH destination, for example user@192.168.1.20. Required for installation.

.PARAMETER IdentityFile
  Private key used by ssh.exe. Defaults to ~/.ssh/id_ed25519.

.PARAMETER RenoDir
  reno checkout. Defaults to the repository containing this script.

.PARAMETER Python
  Python used to run reno. Defaults to <RenoDir>\.venv\Scripts\python.exe.

.PARAMETER Ssh
  ssh.exe path. Defaults to %WINDIR%\System32\OpenSSH\ssh.exe.

.PARAMETER BridgePort
  Loopback port for the bridge control endpoint. Defaults to 8767.

.PARAMETER Uninstall
  Stop the bridge, remove the logon task/startup shortcut and the installed copy.
#>
[CmdletBinding()]
param(
    [string]$Target,
    [string]$IdentityFile = (Join-Path $env:USERPROFILE '.ssh\id_ed25519'),
    [string]$RenoDir,
    [string]$Python,
    [string]$Ssh = (Join-Path $env:WINDIR 'System32\OpenSSH\ssh.exe'),
    [int]$BridgePort = 8767,
    [string]$TaskName = 'RemoteMacBridge',
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $RenoDir) { $RenoDir = Split-Path -Parent (Split-Path -Parent $scriptDir) }
if (-not $Python) { $Python = Join-Path $RenoDir '.venv\Scripts\python.exe' }
$localRoot = Join-Path $env:LOCALAPPDATA 'RemoteMac'
$installDir = Join-Path $localRoot 'bridge'
$installed = Join-Path $installDir 'remote_mac_bridge.py'
$configPath = Join-Path $localRoot 'bridge.json'
$startup = [Environment]::GetFolderPath('Startup')
$shortcutPath = Join-Path $startup 'RemoteMacBridge.lnk'

function Stop-Bridge {
    $matches = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -like '*remote_mac_bridge.py*' }
    $bridgeIds = @($matches | ForEach-Object { [int]$_.ProcessId })
    if ($bridgeIds.Count -gt 0) {
        # Stop the bridge's own ssh child first. Killing only the parent leaves
        # an orphan holding 8766, and the next bridge then treats it as external.
        $children = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
            Where-Object {
                $_.Name -eq 'ssh.exe' -and
                $bridgeIds -contains [int]$_.ParentProcessId
            }
        foreach ($child in $children) {
            try { Stop-Process -Id $child.ProcessId -Force -ErrorAction Stop } catch { }
        }
    }
    foreach ($item in $matches) {
        try { Stop-Process -Id $item.ProcessId -Force -ErrorAction Stop } catch { }
    }
}

function Remove-StartupShortcut {
    if (Test-Path -LiteralPath $shortcutPath) {
        Remove-Item -LiteralPath $shortcutPath -Force
    }
}

if ($Uninstall) {
    Stop-Bridge
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    }
    Remove-StartupShortcut
    if (Test-Path -LiteralPath $installDir) {
        Remove-Item -LiteralPath $installDir -Recurse -Force
    }
    Write-Host "已移除 $TaskName。bridge.json 保留在 $configPath 以便恢复配置。"
    return
}

if (-not $Target) {
    throw '必须提供 -Target <user@host>'
}
if ($BridgePort -ne 8767) {
    throw '当前插件固定使用 8767；不要修改 -BridgePort'
}
if ($Target -notmatch '^[A-Za-z0-9._-]+@[A-Za-z0-9.:\[\]-]+$') {
    throw "Target 格式不正确：$Target"
}
foreach ($path in @($IdentityFile, $Python, $Ssh, $RenoDir)) {
    if (-not (Test-Path -LiteralPath $path)) {
        throw "路径不存在：$path"
    }
}

$pythonw = Join-Path (Split-Path -Parent $Python) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw)) { $pythonw = $Python }

New-Item -ItemType Directory -Path $installDir -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $scriptDir 'remote_mac_bridge.py') -Destination $installed -Force
Copy-Item -LiteralPath (Join-Path $scriptDir 'lan_identity.py') -Destination (Join-Path $installDir 'lan_identity.py') -Force

$config = [ordered]@{
    target        = $Target
    identityFile  = (Resolve-Path -LiteralPath $IdentityFile).Path
    renoDir       = (Resolve-Path -LiteralPath $RenoDir).Path
    python        = (Resolve-Path -LiteralPath $Python).Path
    ssh           = (Resolve-Path -LiteralPath $Ssh).Path
    servicePort   = 8766
    upstreamPort  = 8765
    bridgePort    = $BridgePort
    autoStartReno = $true
}
$config | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $configPath -Encoding utf8NoBOM

Stop-Bridge
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}
Remove-StartupShortcut

$registered = $false
try {
    $action = New-ScheduledTaskAction -Execute $pythonw -Argument ('"{0}"' -f $installed)
    $trigger = New-ScheduledTaskTrigger -AtLogOn
    $settings = New-ScheduledTaskSettingsSet `
        -StartWhenAvailable `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero)
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
        -Settings $settings -Description 'Remote Mac plugin local bridge (reno + ssh tunnel)' | Out-Null
    $registered = $true
    Write-Host "已注册登录任务：$TaskName"
} catch {
    Write-Warning "注册计划任务失败：$($_.Exception.Message)"
}

if (-not $registered) {
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($shortcutPath)
    $link.TargetPath = $pythonw
    $link.Arguments = ('"{0}"' -f $installed)
    $link.WorkingDirectory = $installDir
    $link.WindowStyle = 7
    $link.Description = 'Remote Mac plugin local bridge'
    $link.Save()
    Write-Host "已写入启动文件夹快捷方式：$shortcutPath"
}

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Start-ScheduledTask -TaskName $TaskName
} else {
    Start-Process -FilePath $pythonw -ArgumentList ('"{0}"' -f $installed) -WorkingDirectory $installDir -WindowStyle Hidden
}

$deadline = (Get-Date).AddSeconds(30)
$ready = $false
while ((Get-Date) -lt $deadline) {
    try {
        $status = Invoke-RestMethod -Uri "http://127.0.0.1:$BridgePort/status" `
            -Headers @{ 'X-Remote-Mac-Bridge' = '1'; Origin = 'dsh-app://app' } `
            -TimeoutSec 2
        if ($status.config) { $ready = $true; break }
    } catch {
        Start-Sleep -Milliseconds 500
    }
}
if ($ready) {
    Write-Host "本地连接桥已启动：http://127.0.0.1:$BridgePort"
    Write-Host "在 DSH「我的Mac」里点「一键连接」即可建立 reno 与 SSH 隧道。"
} else {
    Write-Warning '本地连接桥未在 30 秒内就绪；请查看 %LOCALAPPDATA%\RemoteMac\logs\bridge.log。'
}
