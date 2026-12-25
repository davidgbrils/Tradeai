<#
.SYNOPSIS
    Stops NEXUS frontend and/or backend processes tracked in data\run\.
.DESCRIPTION
    Gracefully terminates tracked PIDs and child process trees (with taskkill
    /PID ... /T /F fallback) and cleans stale PID files. Stopping only the
    frontend leaves the detached backend trading service running.
.PARAMETER FrontendOnly
    Stop only the Next.js frontend; keep the backend trading service running.
.PARAMETER BackendOnly
    Stop only the FastAPI backend.
.PARAMETER All
    Stop both frontend and backend (default when no switch is specified).
#>
[CmdletBinding()]
param(
    [switch]$FrontendOnly,
    [switch]$BackendOnly,
    [switch]$All
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ($FrontendOnly -and $BackendOnly) {
    Write-Host "[FAIL] Specify either -FrontendOnly, -BackendOnly, or -All (not both -FrontendOnly and -BackendOnly)." -ForegroundColor Red
    exit 1
}

$stopFrontend = $true
$stopBackend = $true
if ($All) {
    $stopFrontend = $true
    $stopBackend = $true
} elseif ($FrontendOnly) {
    $stopFrontend = $true
    $stopBackend = $false
} elseif ($BackendOnly) {
    $stopFrontend = $false
    $stopBackend = $true
}

$RepoRoot = (Resolve-Path (Join-Path (Join-Path $PSScriptRoot "..") "..")).Path
$RunDir = Join-Path (Join-Path $RepoRoot "data") "run"
$BackendPidFile = Join-Path $RunDir "backend.pid"
$BackendPortFile = Join-Path $RunDir "backend.port"
$FrontendPidFile = Join-Path $RunDir "frontend.pid"
$FrontendPortFile = Join-Path $RunDir "frontend.port"

function Write-Ok {
    param([string]$Message)
    Write-Host "[OK]   $Message" -ForegroundColor Green
}

function Write-Warn {
    param([string]$Message)
    Write-Host "[WARN] $Message" -ForegroundColor Yellow
}

function Write-Info {
    param([string]$Message)
    Write-Host "[INFO] $Message" -ForegroundColor Cyan
}

function Read-TrackedPid {
    param([string]$PidFile)
    if (-not (Test-Path -LiteralPath $PidFile -PathType Leaf)) {
        return $null
    }
    $content = Get-Content -LiteralPath $PidFile -Raw -Encoding UTF8
    if ([string]::IsNullOrWhiteSpace($content)) {
        return $null
    }
    $raw = $content.Trim()
    $parsed = 0
    if ([int]::TryParse($raw, [ref]$parsed) -and $parsed -gt 0) {
        return $parsed
    }
    return $null
}

function Stop-TrackedService {
    param(
        [string]$Name,
        [string]$PidFile,
        [string]$PortFile
    )
    if (-not (Test-Path -LiteralPath $PidFile -PathType Leaf)) {
        Write-Info "$Name is not tracked (no PID file at $PidFile)."
        Remove-Item -LiteralPath $PortFile -ErrorAction SilentlyContinue
        return
    }

    $procId = Read-TrackedPid -PidFile $PidFile
    if ($null -eq $procId) {
        Write-Warn "$Name PID file was invalid or empty; removing stale file."
        Remove-Item -LiteralPath $PidFile -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $PortFile -ErrorAction SilentlyContinue
        return
    }

    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($null -eq $proc) {
        Write-Info "$Name PID $procId is already stopped; cleaning stale PID file."
        Remove-Item -LiteralPath $PidFile -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $PortFile -ErrorAction SilentlyContinue
        return
    }

    Write-Info "Stopping $Name (PID $procId) and child processes..."
    $taskkillCmd = Get-Command "taskkill.exe" -ErrorAction SilentlyContinue
    if ($null -eq $taskkillCmd) {
        $taskkillCmd = Get-Command "taskkill" -ErrorAction SilentlyContinue
    }

    $prevEap = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        if ($null -ne $taskkillCmd) {
            # Graceful tree termination first
            & $taskkillCmd.Source /PID $procId /T 2>$null | Out-Null
        } else {
            Stop-Process -Id $procId -ErrorAction SilentlyContinue
        }

        $deadline = (Get-Date).AddSeconds(5)
        while ((Get-Date) -lt $deadline) {
            if ($null -eq (Get-Process -Id $procId -ErrorAction SilentlyContinue)) {
                break
            }
            Start-Sleep -Milliseconds 300
        }

        if ($null -ne (Get-Process -Id $procId -ErrorAction SilentlyContinue)) {
            Write-Warn "$Name (PID $procId) still running after graceful request; forcing tree stop..."
            if ($null -ne $taskkillCmd) {
                & $taskkillCmd.Source /PID $procId /T /F 2>$null | Out-Null
            } else {
                Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
            }
            Start-Sleep -Milliseconds 500
        }
    } finally {
        $ErrorActionPreference = $prevEap
    }

    $stillAlive = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($null -eq $stillAlive) {
        Write-Ok "$Name stopped (PID $procId)."
    } else {
        Write-Warn "$Name PID $procId may still be terminating."
    }

    Remove-Item -LiteralPath $PidFile -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $PortFile -ErrorAction SilentlyContinue
}

if ($stopFrontend) {
    Stop-TrackedService -Name "Frontend" -PidFile $FrontendPidFile -PortFile $FrontendPortFile
}

if ($stopBackend) {
    Stop-TrackedService -Name "Backend" -PidFile $BackendPidFile -PortFile $BackendPortFile
}

if ($FrontendOnly -and -not $stopBackend) {
    $bePid = Read-TrackedPid -PidFile $BackendPidFile
    Write-Host ""
    if ($null -ne $bePid -and $null -ne (Get-Process -Id $bePid -ErrorAction SilentlyContinue)) {
        Write-Host "Reminder: Frontend stopped, but the NEXUS backend trading service is STILL RUNNING (PID $bePid)." -ForegroundColor Yellow
    } else {
        Write-Host "Reminder: -FrontendOnly leaves the NEXUS backend trading service untouched." -ForegroundColor Yellow
    }
    Write-Host "To stop the backend too, run: .\scripts\windows\stop.ps1 -BackendOnly"
}
