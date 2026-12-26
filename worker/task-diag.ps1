# Diagnose the "Relay Worker" scheduled task. Run in an ADMIN PowerShell:
#   powershell -ExecutionPolicy Bypass -File C:\relay\app\worker\task-diag.ps1
# Writes C:\relay\logs\task-diag.txt (no passwords or tokens: Task Scheduler never returns the password).

#Requires -RunAsAdministrator
$ErrorActionPreference = 'Continue'
$name = 'Relay Worker'
$out = 'C:\relay\logs\task-diag.txt'

# Task Scheduler history is off by default; turn it on so the start attempt below is recorded.
wevtutil set-log Microsoft-Windows-TaskScheduler/Operational /enabled:true

$r = @("== $(Get-Date -Format s)")
$t = Get-ScheduledTask -TaskName $name
$r += "state before: $($t.State)"
$r += ($t.Principal | Format-List UserId, LogonType, RunLevel | Out-String)
$r += ($t.Triggers | Format-List StartBoundary, Delay, Enabled, @{n='Interval';e={$_.Repetition.Interval}}, @{n='Duration';e={$_.Repetition.Duration}} | Out-String)
$r += ($t.Actions | Format-List Execute, Arguments, WorkingDirectory | Out-String)
$r += ($t.Settings | Format-List Enabled, Priority, MultipleInstances, ExecutionTimeLimit, DisallowStartIfOnBatteries, StopIfGoingOnBatteries, RunOnlyIfIdle, RunOnlyIfNetworkAvailable | Out-String)

# Does relay hold "Log on as a batch job"? (needed to run while nobody is signed in)
$sid = (New-Object Security.Principal.NTAccount("$env:COMPUTERNAME\relay")).Translate([Security.Principal.SecurityIdentifier]).Value
$tmp = Join-Path $env:TEMP 'relay-secpol.inf'
secedit /export /cfg $tmp /areas USER_RIGHTS | Out-Null
$batch = (Select-String -Path $tmp -Pattern '^SeBatchLogonRight').Line
$deny = (Select-String -Path $tmp -Pattern '^SeDenyBatchLogonRight').Line
Remove-Item $tmp -ErrorAction SilentlyContinue
$r += "relay SID in SeBatchLogonRight: $([bool]($batch -match [regex]::Escape($sid)) -or ($batch -match '\brelay\b'))"
$r += "SeBatchLogonRight: $batch"
$r += "SeDenyBatchLogonRight: $deny"

$r += "starting the task..."
Start-ScheduledTask -TaskName $name
Start-Sleep -Seconds 30
$i = Get-ScheduledTaskInfo -TaskName $name
$r += "state after 30 s: $((Get-ScheduledTask -TaskName $name).State); last run $($i.LastRunTime); last result 0x{0:X}" -f $i.LastTaskResult
$r += "processes: " + ((Get-Process relay-worker, python -IncludeUserName -ErrorAction SilentlyContinue | ForEach-Object { "$($_.ProcessName)/$($_.Id)/$($_.UserName)" }) -join ', ')
$r += "--- Task Scheduler events (last 5 min)"
$r += (Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-TaskScheduler/Operational'; StartTime=(Get-Date).AddMinutes(-5)} -ErrorAction SilentlyContinue |
       Where-Object { $_.Message -match [regex]::Escape($name) } |
       ForEach-Object { "$($_.TimeCreated.ToString('s')) [$($_.Id)] $($_.Message -replace '\s+', ' ')" })
$r += "--- worker.log tail"
if (Test-Path C:\relay\logs\worker.log) { $r += Get-Content C:\relay\logs\worker.log -Tail 20 } else { $r += '(no worker.log)' }

$r | Out-File $out -Encoding utf8
Write-Host "Wrote $out"
