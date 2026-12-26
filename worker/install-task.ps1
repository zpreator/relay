# Install (or remove) the scheduled task that runs relay-worker at boot as the relay user.
# Run in an ADMIN PowerShell:   powershell -ExecutionPolicy Bypass -File C:\relay\app\worker\install-task.ps1
# Remove it again:              powershell -ExecutionPolicy Bypass -File C:\relay\app\worker\install-task.ps1 -Remove
#
# The task:
# - starts 1 minute after boot, whether or not anyone is signed in (so it needs relay's password,
#   which Task Scheduler stores; this script never prints or saves it);
# - is checked again every 5 minutes, so a worker that crashed is started again (a second copy is
#   never started while one runs);
# - restarts on failure, has no time limit, and runs at below-normal priority.
# It grants relay "Log on as a batch job" if missing (Windows requires it for that kind of task).
# Before changing anything it notes the Python version and any existing task in C:\relay\logs\changes.md
# and exports the old task to C:\relay\logs\task-backup-<time>.xml, so it can be rolled back.

#Requires -RunAsAdministrator
param([switch]$Remove, [string]$TaskName = 'Relay Worker')
$ErrorActionPreference = 'Stop'

$root = 'C:\relay'
$exe = Join-Path $root 'venv\Scripts\relay-worker.exe'
$logs = Join-Path $root 'logs'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
New-Item -ItemType Directory -Force $logs | Out-Null

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
$py = (& (Join-Path $root 'venv\Scripts\python.exe') --version) 2>$null
$lines = @("", "## $(Get-Date -Format 'yyyy-MM-dd HH:mm') install-task.ps1 $(if ($Remove) {'-Remove'})", "- python: $py")
if ($existing) {
    $backup = Join-Path $logs "task-backup-$stamp.xml"
    Export-ScheduledTask -TaskName $TaskName | Out-File $backup -Encoding utf8
    $lines += "- previous task '$TaskName' (state $($existing.State)) exported to $backup"
} else {
    $lines += "- no previous task '$TaskName'"
}

if ($Remove) {
    if ($existing) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        $lines += "- removed"
        Write-Host "Removed '$TaskName'."
    } else {
        Write-Host "No task named '$TaskName'."
    }
    Add-Content (Join-Path $logs 'changes.md') $lines
    return
}

if (-not (Test-Path $exe)) { throw "$exe not found: set up the venv first (worker\README.md)." }

# A task that runs while nobody is signed in logs relay on as a batch job. Windows doesn't give standard
# accounts that right by default (the task then fails with 0x80070569), so grant it to relay alone.
function Grant-BatchLogon([string]$account) {
    $sid = (New-Object Security.Principal.NTAccount($account)).Translate([Security.Principal.SecurityIdentifier]).Value
    $dir = Join-Path $env:TEMP "relay-secpol-$stamp"
    New-Item -ItemType Directory -Force $dir | Out-Null
    secedit /export /cfg "$dir\current.inf" /areas USER_RIGHTS | Out-Null
    $line = (Select-String -Path "$dir\current.inf" -Pattern '^SeBatchLogonRight\s*=' | Select-Object -First 1).Line
    $holders = if ($line) { ($line -split '=', 2)[1].Trim() -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ } } else { @() }
    if ($holders -contains "*$sid") { Remove-Item -Recurse -Force $dir; return $false }
    $new = @($holders) + "*$sid"
    @('[Unicode]', 'Unicode=yes', '[Version]', 'signature="$CHICAGO$"', 'Revision=1', '[Privilege Rights]',
      "SeBatchLogonRight = $($new -join ',')") | Out-File "$dir\grant.inf" -Encoding unicode
    secedit /configure /db "$dir\grant.sdb" /cfg "$dir\grant.inf" /areas USER_RIGHTS /quiet | Out-Null
    $ok = $LASTEXITCODE -eq 0
    Remove-Item -Recurse -Force $dir
    if (-not $ok) { throw "Couldn't grant 'Log on as a batch job' to $account (secedit exit $LASTEXITCODE)." }
    return $true
}
if (Grant-BatchLogon "$env:COMPUTERNAME\relay") {
    $lines += "- granted 'Log on as a batch job' (SeBatchLogonRight) to relay"
    Write-Host "Granted relay 'Log on as a batch job' (needed to run while nobody is signed in)."
}

$cred = Get-Credential -UserName "$env:COMPUTERNAME\relay" `
    -Message 'Password for the relay account. Task Scheduler stores it so the worker can run while nobody is signed in.'
if (-not $cred) { throw 'Cancelled.' }

$action = New-ScheduledTaskAction -Execute $exe -Argument 'run' -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtStartup
$trigger.Delay = 'PT1M'
# Re-check every 5 minutes, indefinitely: starts the worker again if it has exited.
$trigger.Repetition = (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)).Repetition
$settings = New-ScheduledTaskSettingsSet -Priority 7 -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -DontStopOnIdleEnd

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -User $cred.UserName -Password $cred.GetNetworkCredential().Password -RunLevel Limited -Force `
    -Description 'Relay worker: collects Instagram, X and LinkedIn for the Relay server. Runs as relay. See C:\relay\app\worker\README.md' | Out-Null
$cred = $null
$lines += "- registered '$TaskName': at startup (+1 min), re-check every 5 min, user relay, priority 7 (below normal), restart on failure"
Add-Content (Join-Path $logs 'changes.md') $lines

Write-Host "Registered '$TaskName'. Starting it now..."
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 15
$info = Get-ScheduledTaskInfo -TaskName $TaskName
$state = (Get-ScheduledTask -TaskName $TaskName).State
Write-Host ("State: {0}; last result: 0x{1:X}" -f $state, $info.LastTaskResult)
if ($state -eq 'Running') {
    Write-Host 'The worker is running. Its log is C:\relay\logs\worker.log.'
} else {
    Write-Host 'It is not running. 0x8007052E means the password was wrong; otherwise see C:\relay\logs\worker.log.'
}
