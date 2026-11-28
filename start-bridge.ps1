param([switch]$AllowInput, [ValidateRange(5,1800)][int]$Ttl=900, [ValidateRange(2,300)][int]$Idle=120)
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSHOME 'Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1') -Force
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding
# 使用当前PATH中的Python，仓库不再依赖原开发机的用户名或安装盘符。
$script:PythonExe = (Get-Command python.exe -CommandType Application -ErrorAction Stop).Source

# QUERY_LIMITED_INFORMATION only; no VM, input, activation or process changes.
if (-not ('BgiLauncherProcessV1' -as [type])) {
    Add-Type @'
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class BgiLauncherProcessV1 {
 [DllImport("kernel32.dll", SetLastError=true)] static extern IntPtr OpenProcess(uint access, bool inherit, uint id);
 [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern bool QueryFullProcessImageName(IntPtr p, uint flags, StringBuilder path, ref uint size);
 [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr p);
 public static string Image(uint id) {
  IntPtr p=OpenProcess(0x1000,false,id); if(p==IntPtr.Zero) throw new InvalidOperationException("process_unreadable");
  try { uint n=32768; var path=new StringBuilder((int)n);
   if(!QueryFullProcessImageName(p,0,path,ref n)) throw new InvalidOperationException("process_path_unreadable");
   return path.ToString();
  } finally { CloseHandle(p); }
 }
}
'@
}
# Open only for SYNCHRONIZE; the managed overload differs between PowerShell runtimes.
if (-not ('BgiLauncherMutexV1' -as [type])) {
    Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class BgiLauncherMutexV1 {
 [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern IntPtr OpenMutexW(uint access, bool inherit, string name);
 [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
 public static int State(string name) {
  IntPtr handle=OpenMutexW(0x00100000,false,name);
  if(handle==IntPtr.Zero) return Marshal.GetLastWin32Error()==2 ? 0 : -1;
  CloseHandle(handle); return 1;
 }
}
'@
}
function Get-RootKey([string]$RootDirectory) {
    $hash=[Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($RootDirectory)))).Replace('-','').ToLowerInvariant().Substring(0,16) }
    finally { $hash.Dispose() }
}
function Get-BridgeMutexState([string]$RootDirectory) {
    return [BgiLauncherMutexV1]::State(('Local\BGIDebug-'+(Get-RootKey $RootDirectory)+'-bridge'))
}
function Get-BridgeProcessIdentity([int]$BridgePid) {
    $processState=Get-Process -Id $BridgePid -ErrorAction Stop
    return [pscustomobject]@{ Pid=$BridgePid; CreatedUtc=$processState.StartTime.ToUniversalTime(); Path=[BgiLauncherProcessV1]::Image($BridgePid) }
}
function Get-ListenerOwner([int]$Port) {
    $listeners=@(Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $Port -State Listen -ErrorAction Stop)
    if ($listeners.Count -ne 1) { throw 'listener_ambiguous' }
    return [int]$listeners[0].OwningProcess
}
# 清单在本机构建后生成。已有后台还须满足文件修改时间不晚于进程创建时间。
function Test-CoreHashes([string]$RootDirectory, [DateTime]$NotNewerThan=[DateTime]::MaxValue) {
    $manifest=Get-Content -LiteralPath (Join-Path $RootDirectory 'ARTIFACTS.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $runtime=@()
    foreach ($name in @('debug_tool.py','dialogue.py','vision.exe','capture.exe')) {
        $path=Join-Path $RootDirectory $name
        $entry=@($manifest.files | Where-Object { $_.path -eq $path })
        if ($entry.Count -ne 1) { return $false }
        $runtime+=$entry[0]
    }
    $assetPrefix=(Join-Path $RootDirectory 'assets')+'\'
    $assets=@(Get-ChildItem -LiteralPath (Join-Path $RootDirectory 'assets') -File -Recurse -ErrorAction Stop)
    $assetEntries=@($manifest.files | Where-Object { $_.path.StartsWith($assetPrefix,[StringComparison]::OrdinalIgnoreCase) })
    if ($assets.Count -eq 0 -or $assetEntries.Count -ne $assets.Count) { return $false }
    foreach($asset in $assets) {
        $entry=@($assetEntries | Where-Object { $_.path -eq $asset.FullName })
        if ($entry.Count -ne 1) { return $false }
        $runtime+=$entry[0]
    }
    foreach($entry in $runtime) {
        $before=(Get-Item -LiteralPath $entry.path -ErrorAction Stop).LastWriteTimeUtc
        if ($before -gt $NotNewerThan -or (Get-FileHash -LiteralPath $entry.path -Algorithm SHA256).Hash -ne $entry.sha256 -or
            (Get-Item -LiteralPath $entry.path -ErrorAction Stop).LastWriteTimeUtc -ne $before) { return $false }
    }
    return $true
}
function Invoke-BridgePing([string]$ToolPath) {
    $info=New-Object Diagnostics.ProcessStartInfo
    $info.FileName=$script:PythonExe; $info.Arguments='-X utf8 "'+$ToolPath+'" --via-bridge'
    $info.UseShellExecute=$false; $info.CreateNoWindow=$true
    $info.RedirectStandardInput=$true; $info.RedirectStandardOutput=$true; $info.RedirectStandardError=$true
    $probe=New-Object Diagnostics.Process; $probe.StartInfo=$info
    try {
        [void]$probe.Start()
        $stdout=$probe.StandardOutput.ReadToEndAsync(); $stderr=$probe.StandardError.ReadToEndAsync()
        $probe.StandardInput.WriteLine('{"op":"ping"}'); $probe.StandardInput.Close()
        if (-not $probe.WaitForExit(3000)) { $probe.Kill(); $probe.WaitForExit(); throw 'ping_timeout' }
        if ($probe.ExitCode -ne 0 -or $stdout.Result.Length -gt 8192 -or $stderr.Result.Length -gt 0) { throw 'ping_failed' }
        return ($stdout.Result | ConvertFrom-Json)
    } finally { $probe.Dispose() }
}
function Get-BridgeHealth([string]$RootDirectory, [bool]$NeedInput) {
    $unknown=[pscustomobject]@{ State='unknown'; Reason='identity_or_health_unverified'; Pid=$null }
    try {
        $configPath=Join-Path $RootDirectory 'bridge-state\bridge.json'
        if (-not (Test-Path -LiteralPath $configPath -ErrorAction Stop)) {
            if ((Get-BridgeMutexState $RootDirectory) -eq 0) { return [pscustomobject]@{State='absent';Reason='no_bridge';Pid=$null} }
            return $unknown
        }
        $jsonOptions=@{}
        if ((Get-Command ConvertFrom-Json).Parameters.ContainsKey('DateKind')) { $jsonOptions.DateKind='String' }
        $config=Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json @jsonOptions
        if (($config.pid -isnot [int] -and $config.pid -isnot [long]) -or $config.pid -le 0 -or $config.pid -gt [int]::MaxValue -or
            ($config.port -isnot [int] -and $config.port -isnot [long]) -or $config.port -lt 1 -or $config.port -gt 65535 -or
            $config.elevated -isnot [bool] -or $config.input_enabled -isnot [bool] -or $config.created_utc -isnot [string] -or
            $config.secret -isnot [string] -or $config.secret -notmatch '^[A-Za-z0-9_-]{32,256}$') { return $unknown }
        try { $before=Get-BridgeProcessIdentity $config.pid } catch {
            if ((Get-BridgeMutexState $RootDirectory) -eq 0 -and -not (Get-Process -Id $config.pid -ErrorAction SilentlyContinue)) {
                return [pscustomobject]@{State='absent';Reason='stale_dead_process';Pid=$null}
            }
            return $unknown
        }
        $created=[DateTimeOffset]::Parse($config.created_utc,[Globalization.CultureInfo]::InvariantCulture).UtcDateTime
        if ($before.Path -ne $script:PythonExe -or ($created-$before.CreatedUtc).TotalSeconds -lt 0 -or ($created-$before.CreatedUtc).TotalSeconds -gt 10) { return $unknown }
        if (-not (Test-CoreHashes $RootDirectory $before.CreatedUtc) -or (Get-ListenerOwner $config.port) -ne $config.pid) { return $unknown }
        $ping=Invoke-BridgePing (Join-Path $RootDirectory 'debug_tool.py')
        $after=Get-BridgeProcessIdentity $config.pid
        if ($before.CreatedUtc -ne $after.CreatedUtc -or $before.Path -ne $after.Path -or (Get-ListenerOwner $config.port) -ne $config.pid -or
            -not (Test-CoreHashes $RootDirectory $before.CreatedUtc)) { return $unknown }
        if ($ping.protocol -ne 1 -or $ping.status -ne 'success' -or $ping.elevated -isnot [bool] -or $ping.input_enabled -isnot [bool]) { return $unknown }
        if ($ping.elevated -ne $config.elevated -or $ping.input_enabled -ne $config.input_enabled) { return $unknown }
        if (-not $ping.elevated -or $ping.input_enabled -ne $NeedInput) {
            return [pscustomobject]@{State='incompatible';Reason='existing_mode_or_privilege_mismatch';Pid=$config.pid}
        }
        return [pscustomobject]@{State='healthy';Reason='authenticated_listener_verified';Pid=$config.pid;InputEnabled=$ping.input_enabled}
    } catch { return $unknown }
}
function Start-BridgeProcess([string]$ToolPath, [bool]$NeedInput, [int]$SessionTtl, [int]$SessionIdle) {
    $bridgeArgs=@('-X','utf8',('"'+$ToolPath+'"'),'--bridge','--ttl',"$SessionTtl",'--idle',"$SessionIdle")
    if ($NeedInput) { $bridgeArgs+='--allow-input' }
    return Start-Process -FilePath $script:PythonExe -Verb RunAs -WindowStyle Hidden -ArgumentList $bridgeArgs -PassThru
}
function Invoke-BridgeLauncher([string]$RootDirectory, [bool]$NeedInput, [int]$SessionTtl, [int]$SessionIdle) {
    $health=Get-BridgeHealth $RootDirectory $NeedInput
    if ($health.State -eq 'healthy') { return [pscustomobject]@{Status='reused';Pid=$health.Pid;Reason=$health.Reason} }
    if ($health.State -ne 'absent') { return [pscustomobject]@{Status=$health.State;Pid=$health.Pid;Reason=$health.Reason} }
    if (-not (Test-Path -LiteralPath $script:PythonExe) -or -not (Test-CoreHashes $RootDirectory)) { throw 'runtime_or_hash_unverified' }
    $started=Start-BridgeProcess (Join-Path $RootDirectory 'debug_tool.py') $NeedInput $SessionTtl $SessionIdle
    $deadline=[DateTime]::UtcNow.AddSeconds(10)
    while ([DateTime]::UtcNow -lt $deadline) {
        $health=Get-BridgeHealth $RootDirectory $NeedInput
        if ($health.State -eq 'healthy' -and $health.Pid -eq $started.Id) { return [pscustomobject]@{Status='started';Pid=$health.Pid;Reason=$health.Reason} }
        if ($started.HasExited) { throw 'started_process_exited' }
        Start-Sleep -Milliseconds 150
    }
    throw 'startup_not_verified'
}

# Dot sourcing loads functions for isolated tests only; normal entry remains fixed.
if ($MyInvocation.InvocationName -ne '.') {
    $lock=New-Object Threading.Mutex($false,('Local\BGILauncher-'+(Get-RootKey $PSScriptRoot)))
    $locked=$false; $exitCode=2
    try {
        $locked=$lock.WaitOne(0)
        if (-not $locked) { $result=[pscustomobject]@{Status='pending';Reason='launcher_already_in_progress';Pid=$null} }
        else { $result=Invoke-BridgeLauncher $PSScriptRoot ([bool]$AllowInput) $Ttl $Idle }
        if ($result.Status -eq 'reused') { Write-Host '调试后台已经开启，已核验身份和健康；本次直接复用，没有再次请求管理员确认。'; $exitCode=0 }
        elseif ($result.Status -eq 'started') { Write-Host "调试后台启动成功。最长 $Ttl 秒，空闲 $Idle 秒自动退出。"; $exitCode=0 }
        elseif ($result.Status -eq 'pending') { Write-Host '已有启动流程正在进行，请完成原来的管理员确认；本次没有重复启动。' }
        else { Write-Host '未能确认可用后台，或现有输入模式/权限不符；本次没有重复启动，也不宣称已经开启。' }
    } catch {
        $result=[pscustomobject]@{Status='failed';Reason='launch_cancelled_or_failed';Pid=$null}
        Write-Host '启动未完成或管理员确认已取消。请将 launcher-result.json 提供给主会话。'
        $exitCode=1
    } finally {
        if ($locked) { $lock.ReleaseMutex() }; $lock.Dispose()
    }
    $receipt=[ordered]@{status=$result.Status;reason=$result.Reason;pid=$result.Pid;time_utc=[DateTime]::UtcNow.ToString('o');exit_code=$exitCode}
    $receiptDirectory=Join-Path $PSScriptRoot 'launcher-receipts'
    [void][IO.Directory]::CreateDirectory($receiptDirectory)
    $receiptJson=$receipt | ConvertTo-Json
    $receiptJson | Set-Content -LiteralPath (Join-Path $receiptDirectory (([guid]::NewGuid().ToString('N'))+'.json')) -Encoding UTF8
    $receiptJson | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'launcher-result.json') -Encoding UTF8
    exit $exitCode
}
