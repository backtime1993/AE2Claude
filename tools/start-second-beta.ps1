[CmdletBinding()]
param([ValidateRange(15,240)][int]$TimeoutSeconds = 120)
$ErrorActionPreference = 'Stop'
$primary = 18889
$secondary = 19271
$workspaces = Join-Path $env:LOCALAPPDATA 'CodexWorkspaces\Place-WorkspaceWindow.ps1'
$editor = Join-Path $env:ProgramFiles 'Adobe\Adobe After Effects (Beta)\Support Files\AfterFX (Beta).exe'
$folder = Split-Path -Parent $editor

function Get-BetaProcesses {
    Get-Process -Name 'AfterFX (Beta)' -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $editor }
}

function Get-LocalHealth([int]$Port) {
    try {
        Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2 -MaximumRedirection 0 -NoProxy
    } catch { return $null }
}

function Test-SecondHost($Health, [int]$OwnerId) {
    return ($Health -and $Health.status -eq 'ok' -and $Health.pid -eq $OwnerId -and
            $Health.port -eq $secondary -and $Health.hostSlot -eq 'beta-2' -and
            $Health.features.sessionGuard -and $Health.sessionId)
}

# A listening socket can precede preset initialization and modal startup UI.
# Observe the native idle loop without running JSX while the editor is busy.
function Wait-BetaIdle([int]$OwnerId, [string]$SessionId, [datetime]$Until) {
    $previous = 0
    $ready = 0
    do {
        if ([datetime]::UtcNow -ge $Until) {
            throw "Beta PID $OwnerId has not finished starting. Check for a modal dialog before retrying."
        }
        Start-Sleep -Milliseconds 700
        $sample = Get-LocalHealth $secondary
        if (!(Test-SecondHost $sample $OwnerId) -or $sample.sessionId -ne $SessionId) {
            throw 'The second Beta connection changed during startup.'
        }
        $native = $sample.native
        if ($native.idleSeen -and $native.idleCalls -gt $previous -and
            $native.lastIdleAgoMs -lt 750 -and !$sample.execution.busy -and
            !$native.pending -and !$native.running) {
            $ready++
        } else {
            $ready = 0
        }
        $previous = $native.idleCalls
    } until ($ready -ge 4 -and $previous -ge 12)
}

if ($PSVersionTable.PSVersion.Major -lt 7) { throw 'Use PowerShell 7.' }
$running = @(Get-BetaProcesses)
if (!$running.Count) { throw 'Start the primary Beta editor first.' }
$peer = @(Get-NetTCPConnection -State Listen -LocalPort $primary,$secondary -ErrorAction SilentlyContinue)
$existing = Get-LocalHealth $primary
if ($existing.engine -ne 'PyShiftAE' -or $existing.port -ne $primary -or
    @($peer | Where-Object { $_.LocalPort -eq $primary -and $_.OwningProcess -in $running.Id }).Count -ne 1) {
    throw 'No verified primary AE2Claude Beta host. No editor launched.'
}
if ($running.Count -gt 1 -or $secondary -in $peer.LocalPort) {
    $health = Get-LocalHealth $secondary
    if ($running.Count -eq 2 -and $health.pid -in $running.Id -and (Test-SecondHost $health $health.pid)) {
        Wait-BetaIdle $health.pid $health.sessionId ([datetime]::UtcNow.AddSeconds($TimeoutSeconds))
        return [pscustomobject]@{state='already-running';pid=$health.pid;port=$secondary}
    }
    throw 'A second editor or listener already exists. Check both editors before continuing.'
}
$server = Join-Path $folder 'Plug-ins\ae2claude_server.py'
if (!(Select-String -LiteralPath $server -Pattern 'SECOND_BETA_PORT' -SimpleMatch -Quiet)) {
    throw 'Install the multi-instance Beta bridge first.'
}
$cwd = $folder
$qt = Join-Path $folder 'Plug-ins\SBShortcutManager'
if ((Test-Path -LiteralPath (Join-Path $qt 'SBShortcutManager.aex')) -and
    (Test-Path -LiteralPath (Join-Path $qt 'platforms\qwindows.dll'))) {
    $cwd = $qt
}
$process = Start-Process -FilePath $editor -WorkingDirectory $cwd -ArgumentList '-m' -PassThru
$deadline = [datetime]::UtcNow.AddSeconds($TimeoutSeconds)
function Set-BetaWindowPosition {
    if (Test-Path -LiteralPath $workspaces) {
        $placement = & $workspaces -ProcessId $process.Id -TimeoutSeconds $TimeoutSeconds | ConvertFrom-Json
        if (!$placement.verified) { throw "Check Beta window $($process.Id)" }
        return $placement
    }
}
$placement = Set-BetaWindowPosition
do {
    if ($process.HasExited) { throw "Second Beta exited: $($process.ExitCode)" }
    if ([datetime]::UtcNow -gt $deadline) { throw "Check second Beta PID $($process.Id) before retrying." }
    Start-Sleep -Milliseconds 650
    $health = Get-LocalHealth $secondary
} until (Test-SecondHost $health $process.Id)
Wait-BetaIdle $process.Id $health.sessionId $deadline
$placement = Set-BetaWindowPosition
if ((Get-LocalHealth $primary).sessionId -ne $existing.sessionId) {
    throw 'Primary session changed during startup. Recheck both hosts.'
}
[pscustomobject]@{state='connected';pid=$process.Id;port=$secondary;window=$placement}
