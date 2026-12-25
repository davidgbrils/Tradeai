<#
.SYNOPSIS
    Interactive Windows launcher menu for NEXUS AI Quantitative Trading Terminal.
.DESCRIPTION
    Runs prerequisite, MetaTrader 5, NineRouter (127.0.0.1:20128), and service
    health checks on startup, then presents a safe menu to start, inspect,
    stop, test, or back up NEXUS. Never enables live trading or prints secrets.
.PARAMETER Port
    Backend HTTP port (default: 8000).
.PARAMETER FrontendPort
    Frontend HTTP port (default: 3000).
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
$StartScript = Join-Path $PSScriptRoot "start.ps1"
$StopScript = Join-Path $PSScriptRoot "stop.ps1"
$StatusScript = Join-Path $PSScriptRoot "status.ps1"
$TestScript = Join-Path $PSScriptRoot "test.ps1"
$BackupScript = Join-Path $PSScriptRoot "backup.ps1"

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
        [int]$TimeoutMs = 1200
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

function Show-StartupChecks {
    Write-Host "==========================================================" -ForegroundColor Cyan
    Write-Host "  NEXUS AI Quantitative Trading Terminal - Launcher" -ForegroundColor Cyan
    Write-Host "==========================================================" -ForegroundColor Cyan

    # Dependencies (including Python 3.11+ and Node 22+ version checks)
    $pyTag = "MISSING"
    $prevEap = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $pyCmd = Get-Command "python" -ErrorAction SilentlyContinue
        if ($null -eq $pyCmd) {
            $pyCmd = Get-Command "py" -ErrorAction SilentlyContinue
        }
        if ($null -ne $pyCmd) {
            $pyExpr = "import sys; print('%d.%d' % sys.version_info[:2])"
            $pyArgs = @("-c", $pyExpr)
            if ($pyCmd.Name -like "py*") {
                $pyArgs = @("-3", "-c", $pyExpr)
            }
            $pyVer = (& $pyCmd.Source @pyArgs 2>$null | Select-Object -First 1)
            if ($LASTEXITCODE -eq 0 -and -not [string]::IsNullOrWhiteSpace($pyVer)) {
                $pyParts = $pyVer.Trim().Split(".")
                if ($pyParts.Length -ge 2 -and ([int]$pyParts[0] -gt 3 -or ([int]$pyParts[0] -eq 3 -and [int]$pyParts[1] -ge 11))) {
                    $pyTag = "OK($($pyVer.Trim()))"
                } else {
                    $pyTag = "OLD($($pyVer.Trim()))"
                }
            }
        }

        $nodeTag = "MISSING"
        $nodeCmd = Get-Command "node" -ErrorAction SilentlyContinue
        if ($null -ne $nodeCmd) {
            $nVer = (& $nodeCmd.Source --version 2>$null | Select-Object -First 1)
            if (-not [string]::IsNullOrWhiteSpace($nVer)) {
                $nClean = $nVer.Trim().TrimStart("v")
                $nMajor = 0
                if ([int]::TryParse($nClean.Split(".")[0], [ref]$nMajor) -and $nMajor -ge 22) {
                    $nodeTag = "OK($($nVer.Trim()))"
                } else {
                    $nodeTag = "OLD($($nVer.Trim()))"
                }
            }
        }
    } finally {
        $ErrorActionPreference = $prevEap
    }

    $uvTag = "MISSING"
    if ($null -ne (Get-Command "uv" -ErrorAction SilentlyContinue)) {
        $uvTag = "OK"
    }
    $pnpmTag = "MISSING"
    if ($null -ne (Get-Command "pnpm" -ErrorAction SilentlyContinue)) {
        $pnpmTag = "OK"
    }
    Write-Host "  Dependencies : uv=$uvTag | python=$pyTag | node=$nodeTag | pnpm=$pnpmTag"

    # .env
    if (Test-Path -LiteralPath $EnvPath -PathType Leaf) {
        Write-Host "  Config (.env): PRESENT (values redacted)" -ForegroundColor Green
    } else {
        Write-Host "  Config (.env): MISSING (run .\scripts\windows\setup.ps1)" -ForegroundColor Yellow
    }

    # MT5
    $mt5Cfg = $env:MT5_TERMINAL_PATH
    if ([string]::IsNullOrWhiteSpace($mt5Cfg)) {
        $mt5Cfg = Get-DotEnvPathValue -FilePath $EnvPath -Key "MT5_TERMINAL_PATH"
    }
    $mt5Path = Find-MT5Terminal -ConfiguredPath $mt5Cfg
    if ($mt5Path -ne "") {
        Write-Host "  MetaTrader 5 : PRESENT ($mt5Path)" -ForegroundColor Green
    } else {
        Write-Host "  MetaTrader 5 : NOT FOUND (optional for BACKTEST)" -ForegroundColor Yellow
    }

    # NineRouter
    if (Test-TcpPort -HostName "127.0.0.1" -TargetPort 20128 -TimeoutMs 1200) {
        Write-Host "  NineRouter   : REACHABLE (127.0.0.1:20128)" -ForegroundColor Green
    } else {
        Write-Host "  NineRouter   : UNREACHABLE (127.0.0.1:20128)" -ForegroundColor Yellow
    }

    # Backend & Frontend health
    $healthUrl = "http://127.0.0.1:${Port}/api/v1/health"
    try {
        $beResp = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
        $beObj = $beResp.Content | ConvertFrom-Json
        $mode = [string](Get-ObjectProp -Object $beObj -Name "account_mode" -Default "UNKNOWN")
        $statusVal = [string](Get-ObjectProp -Object $beObj -Name "status" -Default "UNKNOWN")
        Write-Host "  Backend API  : ONLINE ($statusVal | Mode: $mode)" -ForegroundColor Green
    } catch {
        Write-Host "  Backend API  : OFFLINE ($healthUrl)" -ForegroundColor Yellow
    }

    $feUrl = "http://127.0.0.1:${FrontendPort}"
    try {
        $feResp = Invoke-WebRequest -Uri $feUrl -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
        Write-Host "  Frontend UI  : ONLINE (HTTP $($feResp.StatusCode) at $feUrl)" -ForegroundColor Green
    } catch {
        Write-Host "  Frontend UI  : OFFLINE ($feUrl)" -ForegroundColor Yellow
    }
    Write-Host "==========================================================" -ForegroundColor Cyan
}

$running = $true
while ($running) {
    Write-Host ""
    Show-StartupChecks
    Write-Host ""
    Write-Host "  [1] Start NEXUS (Safe BACKTEST Default)"
    Write-Host "  [2] Start Backend Only (Headless)"
    Write-Host "  [3] Open Dashboard"
    Write-Host "  [4] Check Status"
    Write-Host "  [5] Stop Frontend Only (Keep Backend Running)"
    Write-Host "  [6] Stop All"
    Write-Host "  [7] Run Tests"
    Write-Host "  [8] Create Backup"
    Write-Host "  [9] Exit"
    Write-Host ""

    $choice = (Read-Host "Select an option (1-9)").Trim()
    try {
        switch ($choice) {
            "1" {
                & $StartScript -Port $Port -FrontendPort $FrontendPort
            }
            "2" {
                & $StartScript -SkipFrontend -NoBrowser -Port $Port -FrontendPort $FrontendPort
            }
            "3" {
                $url = "http://127.0.0.1:${FrontendPort}"
                Write-Host "Opening $url ..." -ForegroundColor Cyan
                Start-Process $url | Out-Null
            }
            "4" {
                & $StatusScript -Port $Port -FrontendPort $FrontendPort
            }
            "5" {
                & $StopScript -FrontendOnly
            }
            "6" {
                & $StopScript -All
            }
            "7" {
                & $TestScript
            }
            "8" {
                & $BackupScript
            }
            "9" {
                Write-Host "Exiting launcher. Note: any running detached NEXUS services stay active." -ForegroundColor Cyan
                $running = $false
            }
            default {
                Write-Host "[WARN] Invalid option '$choice'. Enter a number from 1 to 9." -ForegroundColor Yellow
            }
        }
    } catch {
        Write-Host "[ERROR] Action failed: $($_.Exception.Message)" -ForegroundColor Red
    }

    if ($running) {
        Write-Host ""
        Read-Host "Press Enter to return to menu" | Out-Null
    }
}
