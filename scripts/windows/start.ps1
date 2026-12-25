<#
.SYNOPSIS
    Starts NEXUS backend and frontend as detached background Windows processes.
.DESCRIPTION
    Enforces localhost-only binding (NEXUS_HOST=127.0.0.1) and never flips
    account mode to CENT/STANDARD or enables live trading. The backend trading
    service runs completely detached with hidden window, logs in data\logs\,
    and PID in data\run\backend.pid so closing the browser or frontend never
    stops the backend.
.PARAMETER NoBrowser
    Do not automatically open the dashboard URL in the default browser.
.PARAMETER SkipFrontend
    Start only the FastAPI backend (headless mode).
.PARAMETER Port
    Backend HTTP port (default: 8000).
.PARAMETER FrontendPort
    Frontend HTTP port (default: 3000).
.PARAMETER TimeoutSeconds
    Maximum seconds to wait for readiness checks (default: 90).
#>
[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [switch]$SkipFrontend,
    [ValidateRange(1, 65535)]
    [int]$Port = 8000,
    [ValidateRange(1, 65535)]
    [int]$FrontendPort = 3000,
    [ValidateRange(5, 300)]
    [int]$TimeoutSeconds = 90
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path (Join-Path $PSScriptRoot "..") "..")).Path
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"
$RunDir = Join-Path (Join-Path $RepoRoot "data") "run"
$LogsDir = Join-Path (Join-Path $RepoRoot "data") "logs"

$BackendPidFile = Join-Path $RunDir "backend.pid"
$BackendPortFile = Join-Path $RunDir "backend.port"
$FrontendPidFile = Join-Path $RunDir "frontend.pid"
$FrontendPortFile = Join-Path $RunDir "frontend.port"

$BackendOutLog = Join-Path $LogsDir "backend.out.log"
$BackendErrLog = Join-Path $LogsDir "backend.err.log"
$FrontendOutLog = Join-Path $LogsDir "frontend.out.log"
$FrontendErrLog = Join-Path $LogsDir "frontend.err.log"

$HealthUrl = "http://127.0.0.1:${Port}/api/v1/health"
$FrontendUrl = "http://127.0.0.1:${FrontendPort}"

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

function Write-Fail {
    param([string]$Message)
    Write-Host "[FAIL] $Message" -ForegroundColor Red
}

function Get-ObjectProp {
    param(
        $Object,
        [string]$Name,
        $Default = $null
    )
    if ($null -eq $Object) {
        return $Default
    }
    $prop = $Object.PSObject.Properties[$Name]
    if ($null -eq $prop) {
        return $Default
    }
    return $prop.Value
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

function Test-ProcessAlive {
    param($ProcessId)
    if ($null -eq $ProcessId) {
        return $false
    }
    $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    return ($null -ne $proc)
}

function Test-HttpOk {
    param(
        [string]$Url,
        [int]$TimeoutSec = 3
    )
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        return ($resp.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Get-HealthJson {
    param([string]$Url)
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
        if ($resp.StatusCode -eq 200 -and -not [string]::IsNullOrWhiteSpace($resp.Content)) {
            return ($resp.Content | ConvertFrom-Json)
        }
    } catch {
        return $null
    }
    return $null
}

function Test-TcpPort {
    param(
        [string]$HostName,
        [int]$TargetPort,
        [int]$TimeoutMs = 500
    )
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $ar = $client.BeginConnect($HostName, $TargetPort, $null, $null)
        if (-not $ar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) {
            return $false
        }
        $client.EndConnect($ar)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Show-LogTail {
    param([string]$Path, [int]$Lines = 25)
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        Write-Host "--- Tail of $Path ---" -ForegroundColor DarkYellow
        Get-Content -LiteralPath $Path -Tail $Lines -ErrorAction SilentlyContinue | ForEach-Object {
            Write-Host $_ -ForegroundColor DarkYellow
        }
    }
}

foreach ($dir in @($RunDir, $LogsDir)) {
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
}

# Safe startup environment defaults (never enables live modes)
$env:NEXUS_HOST = "127.0.0.1"
$env:NEXUS_PORT = "$Port"

foreach ($lockVar in @("ALLOW_LIVE_CENT", "ALLOW_LIVE_STANDARD")) {
    $lockVal = [Environment]::GetEnvironmentVariable($lockVar, "Process")
    if (-not [string]::IsNullOrWhiteSpace($lockVal) -and $lockVal.Trim().ToLowerInvariant() -in @("1", "true", "yes", "on")) {
        Write-Warn "$lockVar is set truthy in the current shell environment. start.ps1 will NOT flip account mode automatically."
    }
}

if ($FrontendPort -ne 3000) {
    Write-Warn "Custom FrontendPort=$FrontendPort selected. Ensure NEXUS_ALLOWED_ORIGINS includes http://127.0.0.1:${FrontendPort}."
}

# --- Start FastAPI Backend ---
$uvCmd = Get-Command "uv" -ErrorAction SilentlyContinue
if ($null -eq $uvCmd) {
    Write-Fail "uv not found in PATH. Run .\scripts\windows\setup.ps1 first."
    exit 1
}

$backendRunningPid = Read-TrackedPid -PidFile $BackendPidFile
$backendAlreadyUp = $false
if ($null -ne $backendRunningPid) {
    if ((Test-ProcessAlive -ProcessId $backendRunningPid) -and (Test-HttpOk -Url $HealthUrl)) {
        Write-Info "Backend already running and healthy (PID $backendRunningPid) at $HealthUrl"
        $backendAlreadyUp = $true
    } elseif (Test-ProcessAlive -ProcessId $backendRunningPid) {
        Write-Warn "Backend PID $backendRunningPid is alive but health endpoint $HealthUrl did not respond yet."
    } else {
        Write-Info "Cleaning stale backend PID file (PID $backendRunningPid no longer running)."
        Remove-Item -LiteralPath $BackendPidFile -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $BackendPortFile -ErrorAction SilentlyContinue
        $backendRunningPid = $null
    }
}

if (-not $backendAlreadyUp) {
    if ($null -eq $backendRunningPid -and (Test-TcpPort -HostName "127.0.0.1" -TargetPort $Port)) {
        if (Test-HttpOk -Url $HealthUrl) {
            Write-Warn "Port $Port already serves a healthy NEXUS API instance (untracked PID)."
            $backendAlreadyUp = $true
        } else {
            Write-Fail "Port $Port is already in use by another process. Stop it or pass -Port <other>."
            exit 1
        }
    }
}

if (-not $backendAlreadyUp) {
    Write-Info "Starting NEXUS backend detached on 127.0.0.1:${Port}..."
    $backendArgs = @("run", "uvicorn", "nexus.main:app", "--host", "127.0.0.1", "--port", "$Port")
    $backendProc = Start-Process -FilePath $uvCmd.Source `
        -ArgumentList $backendArgs `
        -WorkingDirectory $BackendDir `
        -WindowStyle Hidden `
        -RedirectStandardOutput $BackendOutLog `
        -RedirectStandardError $BackendErrLog `
        -PassThru

    Set-Content -LiteralPath $BackendPidFile -Value "$($backendProc.Id)" -Encoding ASCII
    Set-Content -LiteralPath $BackendPortFile -Value "$Port" -Encoding ASCII
    $backendRunningPid = $backendProc.Id

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $ready = $false
    while ((Get-Date) -lt $deadline) {
        if (-not (Test-ProcessAlive -ProcessId $backendRunningPid)) {
            Write-Fail "Backend process exited prematurely (PID $backendRunningPid)."
            Show-LogTail -Path $BackendErrLog
            Remove-Item -LiteralPath $BackendPidFile -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath $BackendPortFile -ErrorAction SilentlyContinue
            exit 1
        }
        if (Test-HttpOk -Url $HealthUrl -TimeoutSec 2) {
            $ready = $true
            break
        }
        Start-Sleep -Seconds 1
    }

    if (-not $ready) {
        Write-Fail "Timed out waiting for backend health at $HealthUrl after ${TimeoutSeconds}s."
        Show-LogTail -Path $BackendErrLog
        exit 1
    }
    Write-Ok "Backend started and healthy (PID $backendRunningPid)."
}

$healthPayload = Get-HealthJson -Url $HealthUrl
$activeMode = Get-ObjectProp -Object $healthPayload -Name "account_mode" -Default "UNKNOWN"
$healthStatus = Get-ObjectProp -Object $healthPayload -Name "status" -Default "UNKNOWN"
Write-Info "Backend status: $healthStatus | Active Account Mode: $activeMode"

# --- Start Next.js Frontend ---
$frontendRunningPid = $null
if (-not $SkipFrontend) {
    $nextBuildDir = Join-Path $FrontendDir ".next"
    if (-not (Test-Path -LiteralPath $nextBuildDir -PathType Container)) {
        Write-Fail "Frontend build output (.next) missing. Run .\scripts\windows\setup.ps1 first."
        exit 1
    }

    $frontendRunningPid = Read-TrackedPid -PidFile $FrontendPidFile
    $frontendAlreadyUp = $false
    if ($null -ne $frontendRunningPid) {
        if ((Test-ProcessAlive -ProcessId $frontendRunningPid) -and (Test-HttpOk -Url $FrontendUrl)) {
            Write-Info "Frontend already running and healthy (PID $frontendRunningPid) at $FrontendUrl"
            $frontendAlreadyUp = $true
        } elseif (-not (Test-ProcessAlive -ProcessId $frontendRunningPid)) {
            Write-Info "Cleaning stale frontend PID file (PID $frontendRunningPid no longer running)."
            Remove-Item -LiteralPath $FrontendPidFile -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath $FrontendPortFile -ErrorAction SilentlyContinue
            $frontendRunningPid = $null
        }
    }

    if (-not $frontendAlreadyUp) {
        if ($null -eq $frontendRunningPid -and (Test-TcpPort -HostName "127.0.0.1" -TargetPort $FrontendPort)) {
            if (Test-HttpOk -Url $FrontendUrl) {
                Write-Warn "Port $FrontendPort already serves HTTP 200 (untracked PID)."
                $frontendAlreadyUp = $true
            } else {
                Write-Fail "Port $FrontendPort is already in use by another process. Stop it or pass -FrontendPort <other>."
                exit 1
            }
        }
    }

    if (-not $frontendAlreadyUp) {
        $nodeCmd = Get-Command "node" -ErrorAction SilentlyContinue
        $nextBinRel = "node_modules\next\dist\bin\next"
        $nextBin = Join-Path $FrontendDir $nextBinRel
        $frontendExe = ""
        $frontendArgs = @()

        if (($null -ne $nodeCmd) -and (Test-Path -LiteralPath $nextBin -PathType Leaf)) {
            $frontendExe = $nodeCmd.Source
            $frontendArgs = @($nextBinRel, "start", "--hostname", "127.0.0.1", "--port", "$FrontendPort")
        } else {
            $pnpmCmd = Get-Command "pnpm" -ErrorAction SilentlyContinue
            if ($null -eq $pnpmCmd) {
                Write-Fail "Neither node+next nor pnpm found. Run .\scripts\windows\setup.ps1 first."
                exit 1
            }
            $frontendExe = $pnpmCmd.Source
            $frontendArgs = @("exec", "next", "start", "--hostname", "127.0.0.1", "--port", "$FrontendPort")
        }

        Write-Info "Starting NEXUS frontend detached on 127.0.0.1:${FrontendPort}..."
        $frontendProc = Start-Process -FilePath $frontendExe `
            -ArgumentList $frontendArgs `
            -WorkingDirectory $FrontendDir `
            -WindowStyle Hidden `
            -RedirectStandardOutput $FrontendOutLog `
            -RedirectStandardError $FrontendErrLog `
            -PassThru

        Set-Content -LiteralPath $FrontendPidFile -Value "$($frontendProc.Id)" -Encoding ASCII
        Set-Content -LiteralPath $FrontendPortFile -Value "$FrontendPort" -Encoding ASCII
        $frontendRunningPid = $frontendProc.Id

        $feDeadline = (Get-Date).AddSeconds($TimeoutSeconds)
        $feReady = $false
        while ((Get-Date) -lt $feDeadline) {
            if (-not (Test-ProcessAlive -ProcessId $frontendRunningPid)) {
                Write-Fail "Frontend process exited prematurely (PID $frontendRunningPid)."
                Show-LogTail -Path $FrontendErrLog
                Remove-Item -LiteralPath $FrontendPidFile -ErrorAction SilentlyContinue
                Remove-Item -LiteralPath $FrontendPortFile -ErrorAction SilentlyContinue
                exit 1
            }
            if (Test-HttpOk -Url $FrontendUrl -TimeoutSec 2) {
                $feReady = $true
                break
            }
            Start-Sleep -Seconds 1
        }

        if (-not $feReady) {
            Write-Fail "Timed out waiting for frontend at $FrontendUrl after ${TimeoutSeconds}s."
            Show-LogTail -Path $FrontendErrLog
            exit 1
        }
        Write-Ok "Frontend started and serving HTTP 200 (PID $frontendRunningPid)."
    }

    if (-not $NoBrowser) {
        Write-Info "Opening dashboard in default browser: $FrontendUrl"
        Start-Process $FrontendUrl | Out-Null
    }
} else {
    Write-Info "SkipFrontend specified; backend is running headless."
}

Write-Host ""
Write-Host "=== NEXUS Running ===" -ForegroundColor Green
Write-Host "  Backend API : http://127.0.0.1:${Port}  (Health: $HealthUrl)"
Write-Host "  Account Mode: $activeMode"
if (-not $SkipFrontend) {
    Write-Host "  Frontend UI : $FrontendUrl"
}
Write-Host "  Logs        : $LogsDir"
Write-Host "  PIDs        : $RunDir"
Write-Host ""
Write-Host "Note: Closing the browser or stopping the frontend (-FrontendOnly) NEVER stops the backend trading service." -ForegroundColor Cyan
Write-Host "To stop all services: .\scripts\windows\stop.ps1 -All"
