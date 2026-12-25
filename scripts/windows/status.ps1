<#
.SYNOPSIS
    Displays runtime health and configuration status for NEXUS on Windows.
.DESCRIPTION
    Reports Backend PID and /api/v1/health JSON summary, Frontend PID and HTTP
    check, active Account Mode (BACKTEST/DEMO/CENT/STANDARD), NineRouter TCP
    reachability (127.0.0.1:20128), MetaTrader 5 terminal presence, and log
    file paths. Never prints raw secrets or .env credentials.
.PARAMETER Port
    Backend port override (defaults to data\run\backend.port or 8000).
.PARAMETER FrontendPort
    Frontend port override (defaults to data\run\frontend.port or 3000).
#>
[CmdletBinding()]
param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8000,
    [ValidateRange(1, 65535)]
    [int]$FrontendPort = 3000
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path (Join-Path $PSScriptRoot "..") "..")).Path
$EnvPath = Join-Path $RepoRoot ".env"
$RunDir = Join-Path (Join-Path $RepoRoot "data") "run"
$LogsDir = Join-Path (Join-Path $RepoRoot "data") "logs"

$BackendPidFile = Join-Path $RunDir "backend.pid"
$BackendPortFile = Join-Path $RunDir "backend.port"
$FrontendPidFile = Join-Path $RunDir "frontend.pid"
$FrontendPortFile = Join-Path $RunDir "frontend.port"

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

function Read-IntFile {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return $null
    }
    $content = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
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

function Get-DotEnvPathValue {
    param(
        [string]$FilePath,
        [string]$Key
    )
    if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
        return ""
    }
    foreach ($rawLine in (Get-Content -LiteralPath $FilePath -Encoding UTF8)) {
        $line = $rawLine.Trim()
        if ($line -eq "" -or $line.StartsWith("#")) {
            continue
        }
        $eqIdx = $line.IndexOf("=")
        if ($eqIdx -lt 1) {
            continue
        }
        if ($line.Substring(0, $eqIdx).Trim() -eq $Key) {
            $v = $line.Substring($eqIdx + 1).Trim()
            if (($v.StartsWith('"') -and $v.EndsWith('"')) -or ($v.StartsWith("'") -and $v.EndsWith("'"))) {
                if ($v.Length -ge 2) {
                    $v = $v.Substring(1, $v.Length - 2)
                }
            }
            return $v
        }
    }
    return ""
}

function Test-TcpPort {
    param(
        [string]$HostName,
        [int]$TargetPort,
        [int]$TimeoutMs = 1500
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

function Find-MT5Terminal {
    param([string]$ConfiguredPath)
    $candidates = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($ConfiguredPath)) {
        $candidates.Add($ConfiguredPath)
    }
    foreach ($p in @(
        "C:\Program Files\MetaTrader 5\terminal64.exe",
        "C:\Program Files (x86)\MetaTrader 5\terminal64.exe",
        "C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe",
        "C:\Program Files\Exness MetaTrader 5\terminal64.exe",
        "C:\Program Files\Pepperstone MetaTrader 5\terminal64.exe",
        "C:\Program Files\ICMarkets MetaTrader 5\terminal64.exe",
        "C:\Program Files\XM Global MT5\terminal64.exe"
    )) {
        $candidates.Add($p)
    }
    foreach ($root in @([Environment]::GetEnvironmentVariable("ProgramFiles"), [Environment]::GetEnvironmentVariable("ProgramFiles(x86)"))) {
        if (-not [string]::IsNullOrWhiteSpace($root) -and (Test-Path -LiteralPath $root -PathType Container)) {
            $dirs = Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -like "*MetaTrader*" -or $_.Name -like "*MT5*" }
            foreach ($d in @($dirs)) {
                $candidates.Add((Join-Path $d.FullName "terminal64.exe"))
            }
        }
    }
    foreach ($path in $candidates) {
        if (-not [string]::IsNullOrWhiteSpace($path) -and (Test-Path -LiteralPath $path -PathType Leaf)) {
            return $path
        }
    }
    return ""
}

if (-not $PSBoundParameters.ContainsKey("Port")) {
    $savedBePort = Read-IntFile -Path $BackendPortFile
    if ($null -ne $savedBePort) {
        $Port = $savedBePort
    }
}
if (-not $PSBoundParameters.ContainsKey("FrontendPort")) {
    $savedFePort = Read-IntFile -Path $FrontendPortFile
    if ($null -ne $savedFePort) {
        $FrontendPort = $savedFePort
    }
}

$HealthUrl = "http://127.0.0.1:${Port}/api/v1/health"
$FrontendUrl = "http://127.0.0.1:${FrontendPort}"

Write-Host "=== NEXUS Runtime Status ===" -ForegroundColor Cyan
Write-Host "Repository : $RepoRoot"

# --- Backend ---
Write-Host ""
Write-Host "[Backend API]" -ForegroundColor Cyan
$bePid = Read-IntFile -Path $BackendPidFile
if ($null -eq $bePid) {
    Write-Host "  PID        : STOPPED (no backend.pid)" -ForegroundColor Yellow
} elseif ($null -ne (Get-Process -Id $bePid -ErrorAction SilentlyContinue)) {
    Write-Host "  PID        : RUNNING (PID $bePid)" -ForegroundColor Green
} else {
    Write-Host "  PID        : STALE PID ($bePid not running)" -ForegroundColor Yellow
}

$healthObj = $null
$healthRaw = ""
try {
    $resp = Invoke-WebRequest -Uri $HealthUrl -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
    $healthRaw = $resp.Content
    if ($resp.StatusCode -eq 200 -and -not [string]::IsNullOrWhiteSpace($healthRaw)) {
        $healthObj = $healthRaw | ConvertFrom-Json
    }
    Write-Host "  HTTP Check : HTTP $($resp.StatusCode) ($HealthUrl)" -ForegroundColor Green
} catch {
    Write-Host "  HTTP Check : UNREACHABLE ($HealthUrl)" -ForegroundColor Yellow
}

$activeMode = "UNKNOWN (backend offline)"
if ($null -ne $healthObj) {
    $activeMode = [string](Get-ObjectProp -Object $healthObj -Name "account_mode" -Default "UNKNOWN")
    $details = Get-ObjectProp -Object $healthObj -Name "details"
    $centLocked = Get-ObjectProp -Object $details -Name "cent_locked" -Default "unknown"
    $stdLocked = Get-ObjectProp -Object $details -Name "standard_locked" -Default "unknown"
    $statusVal = [string](Get-ObjectProp -Object $healthObj -Name "status" -Default "UNKNOWN")
    $versionVal = [string](Get-ObjectProp -Object $healthObj -Name "version" -Default "unknown")
    $dbOk = Get-ObjectProp -Object $healthObj -Name "db_ok" -Default $false
    $duckOk = Get-ObjectProp -Object $healthObj -Name "duckdb_ok" -Default $false
    $mt5Conn = Get-ObjectProp -Object $healthObj -Name "mt5_connected" -Default $false
    $mt5Msg = [string](Get-ObjectProp -Object $healthObj -Name "mt5_status" -Default "")
    $llmReach = Get-ObjectProp -Object $healthObj -Name "llm_reachable" -Default $false
    $llmStat = [string](Get-ObjectProp -Object $healthObj -Name "llm_status" -Default "")
    $paused = Get-ObjectProp -Object $healthObj -Name "emergency_paused" -Default $false

    Write-Host "  Health     : $statusVal (version $versionVal)"
    Write-Host "  SQLite DB  : $dbOk | DuckDB Parquet: $duckOk"
    Write-Host "  MT5 Status : connected=$mt5Conn ($mt5Msg)"
    Write-Host "  LLM Status : reachable=$llmReach ($llmStat)"
    Write-Host "  Paused     : $paused"
    Write-Host "  Mode Locks : cent_locked=$centLocked | standard_locked=$stdLocked"
    Write-Host "  Health JSON: $($healthObj | ConvertTo-Json -Compress -Depth 4)" -ForegroundColor DarkGray
}

# --- Account Mode Highlight ---
Write-Host ""
Write-Host "[Active Account Mode]" -ForegroundColor Cyan
$modeColor = "Yellow"
if ($activeMode -eq "BACKTEST") {
    $modeColor = "Green"
} elseif ($activeMode -eq "DEMO") {
    $modeColor = "Cyan"
} elseif ($activeMode -in @("CENT", "STANDARD")) {
    $modeColor = "Red"
}
Write-Host "  Mode       : $activeMode" -ForegroundColor $modeColor

# --- Frontend ---
Write-Host ""
Write-Host "[Frontend UI]" -ForegroundColor Cyan
$fePid = Read-IntFile -Path $FrontendPidFile
if ($null -eq $fePid) {
    Write-Host "  PID        : STOPPED (no frontend.pid)" -ForegroundColor Yellow
} elseif ($null -ne (Get-Process -Id $fePid -ErrorAction SilentlyContinue)) {
    Write-Host "  PID        : RUNNING (PID $fePid)" -ForegroundColor Green
} else {
    Write-Host "  PID        : STALE PID ($fePid not running)" -ForegroundColor Yellow
}

try {
    $feResp = Invoke-WebRequest -Uri $FrontendUrl -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
    Write-Host "  HTTP Check : HTTP $($feResp.StatusCode) ($FrontendUrl)" -ForegroundColor Green
} catch {
    Write-Host "  HTTP Check : UNREACHABLE ($FrontendUrl)" -ForegroundColor Yellow
}

# --- NineRouter & MT5 ---
Write-Host ""
Write-Host "[Host Integrations]" -ForegroundColor Cyan
if (Test-TcpPort -HostName "127.0.0.1" -TargetPort 20128 -TimeoutMs 1500) {
    Write-Host "  NineRouter : REACHABLE (127.0.0.1:20128)" -ForegroundColor Green
} else {
    Write-Host "  NineRouter : UNREACHABLE (127.0.0.1:20128)" -ForegroundColor Yellow
}

$configuredMt5 = $env:MT5_TERMINAL_PATH
if ([string]::IsNullOrWhiteSpace($configuredMt5)) {
    $configuredMt5 = Get-DotEnvPathValue -FilePath $EnvPath -Key "MT5_TERMINAL_PATH"
}
$mt5Found = Find-MT5Terminal -ConfiguredPath $configuredMt5
if ($mt5Found -ne "") {
    Write-Host "  MT5 Term   : PRESENT ($mt5Found)" -ForegroundColor Green
} else {
    Write-Host "  MT5 Term   : NOT FOUND (terminal64.exe absent; BACKTEST unaffected)" -ForegroundColor Yellow
}

# --- Log & PID Paths ---
Write-Host ""
Write-Host "[Files & Logs]" -ForegroundColor Cyan
$pathsToShow = @(
    @{ Label = "Backend PID "; Path = $BackendPidFile },
    @{ Label = "Frontend PID"; Path = $FrontendPidFile },
    @{ Label = "Backend Out "; Path = (Join-Path $LogsDir "backend.out.log") },
    @{ Label = "Backend Err "; Path = (Join-Path $LogsDir "backend.err.log") },
    @{ Label = "Frontend Out"; Path = (Join-Path $LogsDir "frontend.out.log") },
    @{ Label = "Frontend Err"; Path = (Join-Path $LogsDir "frontend.err.log") }
)
foreach ($entry in $pathsToShow) {
    $existsTag = "missing"
    if (Test-Path -LiteralPath $entry.Path -PathType Leaf) {
        $sizeBytes = (Get-Item -LiteralPath $entry.Path).Length
        $existsTag = "exists, ${sizeBytes} bytes"
    }
    Write-Host "  $($entry.Label): $($entry.Path) ($existsTag)"
}
Write-Host ""
