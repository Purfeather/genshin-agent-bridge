$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'start-bridge.ps1')
if (-not ('BgiMutexFixtureV1' -as [type])) {
 Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class BgiMutexFixtureV1 {
 [StructLayout(LayoutKind.Sequential)] struct SA { public int length; public IntPtr descriptor; public int inherit; }
 [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern bool ConvertStringSecurityDescriptorToSecurityDescriptorW(string text,uint revision,out IntPtr sd,out uint size);
 [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern IntPtr CreateMutexExW(ref SA sa,string name,uint flags,uint access);
 [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern IntPtr OpenMutexW(uint access,bool inherit,string name);
 [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr value);
 [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr value);
 public static IntPtr Restricted(string name) {
  IntPtr sd; uint size;
  if(!ConvertStringSecurityDescriptorToSecurityDescriptorW("D:P(D;;0x00100000;;;WD)(A;;0x00000001;;;WD)",1,out sd,out size)) throw new Exception("fixture_acl_failed");
  try { var sa=new SA { length=Marshal.SizeOf(typeof(SA)),descriptor=sd,inherit=0 };
   IntPtr h=CreateMutexExW(ref sa,name,0,1); if(h==IntPtr.Zero) throw new Exception("fixture_create_failed");return h;
  } finally { LocalFree(sd); }
 }
 public static int Error(string name) {
  IntPtr h=OpenMutexW(0x00100000,false,name);if(h==IntPtr.Zero)return Marshal.GetLastWin32Error();CloseHandle(h);return 0;
 }
}
'@
}
$checks=New-Object Collections.Generic.List[object]
function Check($Name,$Passed) {$checks.Add([pscustomobject]@{test=$Name;passed=[bool]$Passed});if(-not $Passed){throw "Failed: $Name"}}
$testRoot=Join-Path $PSScriptRoot ('mutex-selftest-'+[guid]::NewGuid().ToString('N'))
$name='Local\BGIDebug-'+(Get-RootKey $testRoot)+'-bridge'
$mutex=$null;$eventHandle=$null;$restricted=[IntPtr]::Zero;$completed=$false;$failure=$null
try {
 Check 'absent_native_error_2' ([BgiMutexFixtureV1]::Error($name) -eq 2)
 Check 'absent_mutex' ((Get-BridgeMutexState $testRoot) -eq 0)
 Check 'missing_config_and_absent_is_absent' ((Get-BridgeHealth $testRoot $true).State -eq 'absent')
 $mutex=New-Object Threading.Mutex($false,$name)
 Check 'existing_unowned_mutex_is_present' ((Get-BridgeMutexState $testRoot) -eq 1)
 Check 'present_without_config_stays_unknown' ((Get-BridgeHealth $testRoot $true).State -eq 'unknown')
 $mutex.Dispose();$mutex=$null
 $eventHandle=New-Object Threading.EventWaitHandle($false,[Threading.EventResetMode]::ManualReset,$name)
 Check 'event_collision_error_6' ([BgiMutexFixtureV1]::Error($name) -eq 6)
 Check 'wrong_object_type_stays_unknown' ((Get-BridgeMutexState $testRoot) -eq -1)
 $eventHandle.Dispose();$eventHandle=$null
 $restricted=[BgiMutexFixtureV1]::Restricted($name)
 Check 'real_sync_access_denied_5' ([BgiMutexFixtureV1]::Error($name) -eq 5)
 Check 'access_denied_stays_unknown' ((Get-BridgeMutexState $testRoot) -eq -1)
 $script:StartCalls=0
 function Start-BridgeProcess {$script:StartCalls++;throw 'UNEXPECTED_START'}
 $r=Invoke-BridgeLauncher $testRoot $true 30 10
 Check 'access_denied_never_starts' ($r.Status -eq 'unknown' -and $script:StartCalls -eq 0)
 [void][BgiMutexFixtureV1]::CloseHandle($restricted);$restricted=[IntPtr]::Zero
 Check 'all_owned_objects_closed' ((Get-BridgeMutexState $testRoot) -eq 0)
 $completed=$true
} catch {$failure=$_.Exception.Message;throw}
finally {
 if($mutex){$mutex.Dispose()};if($eventHandle){$eventHandle.Dispose()}
 if($restricted -ne [IntPtr]::Zero){[void][BgiMutexFixtureV1]::CloseHandle($restricted)}
 @{time_utc=[DateTime]::UtcNow.ToString('o');completed=$completed;passed=($completed -and $checks.Count -eq 11);tests=$checks.ToArray();error=$failure;desktop_actions=0;game_actions=0;real_bridge_started=0} |
  ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'LAUNCHER_MUTEX_SELFTEST.json') -Encoding UTF8
}
Write-Output ('Mutex regression: '+$checks.Count+' PASS')
