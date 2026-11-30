<#
.SYNOPSIS
    Register (or remove) the daily Windows Task Scheduler job for the
    LinkedIn build-in-public automation.

.DESCRIPTION
    Runs main.py every day at 20:30 local time using pythonw.exe, so no console
    window appears. Logs still go to automation.log next to the project.

    The task is registered with -LogonType Interactive on purpose: the approval
    dialog needs a desktop session. A task set to "run whether user is logged
    on or not" runs in session 0, where the approval window would be invisible
    and the run would hang until it timed out.

.PARAMETER RunAt
    Local time to run, 24h "HH:mm". Default 20:30 (8:30 PM IST).

.PARAMETER NoWake
    Do not wake the machine from sleep for the run.

.PARAMETER Unregister
    Delete the scheduled task instead of creating it.

.PARAMETER DryRun
    Validate everything and print what would happen, without touching Task Scheduler.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup_task.ps1 -DryRun

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup_task.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup_task.ps1 -RunAt 21:15 -NoWake

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup_task.ps1 -Unregister
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$TaskName = "LinkedIn Daily BuildInPublic",
    [string]$RunAt = "20:30",
    [string]$PythonExe = "",
    [switch]$NoWake,
    [switch]$Unregister,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

if ($DryRun) {
    Write-Host "DRY RUN: no scheduled task will be created or removed." -ForegroundColor Yellow
}

$ProjectDir = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$MainScript = Join-Path $ProjectDir "main.py"

function Write-Step($Message) { Write-Host "==> $Message" -ForegroundColor Cyan }
function Write-Ok($Message)   { Write-Host "    $Message" -ForegroundColor Green }
function Write-Warn2($Message) { Write-Host "    $Message" -ForegroundColor Yellow }

# --------------------------------------------------------------- preflight
if (-not (Test-Path $MainScript)) {
    throw "main.py not found in $ProjectDir. Run this script from the project folder."
}

if ($Unregister) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($null -eq $existing) {
        Write-Warn2 "Task '$TaskName' is not registered."
        return
    }
    if ($DryRun) {
        Write-Warn2 "Would unregister task '$TaskName'."
        return
    }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Ok "Removed scheduled task '$TaskName'."
    return
}

if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    $PythonExe = Join-Path $ProjectDir ".venv\Scripts\pythonw.exe"
}
if (-not (Test-Path $PythonExe)) {
    throw @"
pythonw.exe not found at: $PythonExe

Create the virtual environment first:
    cd "$ProjectDir"
    & "C:\Users\$env:USERNAME\AppData\Roaming\uv\python\cpython-3.11.15-windows-x86_64-none\python.exe" -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt

Or pass -PythonExe "C:\path\to\pythonw.exe".
"@
}

$timeOfDay = [datetime]::ParseExact($RunAt, "HH:mm", [System.Globalization.CultureInfo]::InvariantCulture)

# --------------------------------------------------------------- timezone
$tz = (Get-TimeZone).Id
if ($tz -ne "India Standard Time") {
    Write-Warn2 "System time zone is '$tz', not India Standard Time."
    Write-Warn2 "The trigger uses LOCAL time, so 8:30 PM IST requires an IST clock."
}

# --------------------------------------------------------------- task parts
Write-Step "Registering scheduled task '$TaskName'"

$identity  = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited

$action = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "`"$MainScript`" --no-console" `
    -WorkingDirectory $ProjectDir

$trigger = New-ScheduledTaskTrigger -Daily -At $timeOfDay

$settingsParams = @{
    StartWhenAvailable        = $true
    AllowStartIfOnBatteries   = $true
    DontStopIfGoingOnBatteries = $true
    ExecutionTimeLimit        = (New-TimeSpan -Hours 2)
    MultipleInstances         = "IgnoreNew"
}
if (-not $NoWake) { $settingsParams["WakeToRun"] = $true }
$taskSettings = New-ScheduledTaskSettingsSet @settingsParams

if ($DryRun) {
    Write-Step "Task definition validated"
    Write-Host "  Name        : $TaskName"
    Write-Host "  Runs        : daily at $($timeOfDay.ToString('HH:mm')) (local time)"
    Write-Host "  Executable  : $PythonExe"
    Write-Host "  Arguments   : `"$MainScript`" --no-console"
    Write-Host "  Working dir : $ProjectDir"
    Write-Warn2 "Dry run: nothing was registered. Re-run without -DryRun to create the task."
    return
}

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $taskSettings `
    -Principal $principal `
    -Description "Generate and publish a daily LinkedIn build-in-public post from a screenshot." `
    -Force | Out-Null

Write-Ok "Task registered."
Write-Host ""
Write-Host "  Name        : $TaskName"
Write-Host "  Runs        : daily at $($timeOfDay.ToString('HH:mm')) (local time)"
Write-Host "  Executable  : $PythonExe"
Write-Host "  Arguments   : `"$MainScript`" --no-console"
Write-Host "  Working dir : $ProjectDir"
Write-Host "  Logon type  : Interactive (needs you to be signed in for the approval dialog)"
Write-Host ""

$info = Get-ScheduledTaskInfo -TaskName $TaskName
Write-Host "  Next run    : $($info.NextRunTime)"
Write-Host ""
Write-Host "Useful commands:" -ForegroundColor Cyan
Write-Host "  Start-ScheduledTask -TaskName `"$TaskName`"          # run it now"
Write-Host "  Get-ScheduledTaskInfo -TaskName `"$TaskName`"        # last result / next run"
Write-Host "  Get-Content `"$ProjectDir\automation.log`" -Tail 40 # check the log"
Write-Host ""
Write-Warn2 "The machine must be awake and you must be signed in at run time."
Write-Warn2 "Keep the laptop on AC power; screenshots are only processed when present."
