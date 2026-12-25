<#
.SYNOPSIS
    Prepares a Windows host for the NEXUS AI Quantitative Trading Terminal.
.DESCRIPTION
    Checks Windows OS, Python 3.11+, uv, Node.js 22+, pnpm, MetaTrader 5 terminal
    paths, and NineRouter TCP reachability (127.0.0.1:20128). Creates .env from
    .env.example only if missing, syncs backend/frontend dependencies, applies
    Alembic migrations, seeds sample synthetic market data and virtual office
    assets when missing, and builds the frontend. Never starts live trading.
.NOTES
    PowerShell 5.1 and PowerShell 7+ compatible.
    If execution policy blocks local scripts, run:
      powershell -ExecutionPolicy Bypass -File .\scripts\windows\setup.ps1
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path (Join-Path $PSScriptRoot "..") "..")).Path
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"
$EnvExamplePath = Join-Path $RepoRoot ".env.example"
$EnvPath = Join-Path $RepoRoot ".env"
$RunDir = Join-Path (Join-Path $RepoRoot "data") "run"
$LogsDir = Join-Path (Join-Path $RepoRoot "data") "logs"
$BackupsDir = Join-Path $RepoRoot "backups"
$OfficeManifestPath = Join-Path (Join-Path (Join-Path $FrontendDir "public") "office-assets") "manifest.json"
$SeedScriptPath = Join-Path (Join-Path $RepoRoot "scripts") "seed_sample_market_data.py"
$OfficeAssetsScriptPath = Join-Path (Join-Path $RepoRoot "scripts") "generate_office_assets.py"

function Write-Section {
    param([string]$Title)
    Write-Host ""
    Write-Host "=== $Title ===" -ForegroundColor Cyan
}

function Write-Ok {
    param([string]$Message)
    Write-Host "[OK]   $Message" -ForegroundColor Green
}

function Write-Warn {
    param([string]$Message)
    Write-Host "[WARN] $Message" -ForegroundColor Yellow
}

function Write-Fail {
    param([string]$Message)
    Write-Host "[FAIL] $Message" -ForegroundColor Red
}

function Get-DotEnvPathValue {
    param(
        [string]$FilePath,
        [string]$Key
    )
    if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
        return ""
    }
    $lines = Get-Content -LiteralPath $FilePath -Encoding UTF8
    foreach ($rawLine in $lines) {
        $line = $rawLine.Trim()
        if ($line -eq "" -or $line.StartsWith("#")) {
            continue
        }
        $eqIdx = $line.IndexOf("=")
        if ($eqIdx -lt 1) {
            continue
        }
        $k = $line.Substring(0, $eqIdx).Trim()
        if ($k -eq $Key) {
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

function Resolve-BackendDataDir {
    param(
        [string]$RawPath,
        [string]$DefaultRelative
    )
    $candidate = $RawPath
    if ([string]::IsNullOrWhiteSpace($candidate)) {
        $candidate = $DefaultRelative
    }
    if ([System.IO.Path]::IsPathRooted($candidate)) {
        return $candidate
    }
    return [System.IO.Path]::GetFullPath((Join-Path $BackendDir $candidate))
}

function Test-TcpPort {
    param(
        [string]$HostName,
        [int]$Port,
        [int]$TimeoutMs = 1500
    )
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $asyncResult = $client.BeginConnect($HostName, $Port, $null, $null)
        $connected = $asyncResult.AsyncWaitHandle.WaitOne($TimeoutMs, $false)
        if (-not $connected) {
            return $false
        }
        $client.EndConnect($asyncResult)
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
    $commonPaths = @(
        "C:\Program Files\MetaTrader 5\terminal64.exe",
        "C:\Program Files (x86)\MetaTrader 5\terminal64.exe",
        "C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe",
        "C:\Program Files\Exness MetaTrader 5\terminal64.exe",
        "C:\Program Files\Pepperstone MetaTrader 5\terminal64.exe",
        "C:\Program Files\ICMarkets MetaTrader 5\terminal64.exe",
        "C:\Program Files\XM Global MT5\terminal64.exe"
    )
    foreach ($p in $commonPaths) {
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

function Get-PythonVersionInfo {
    $verExpr = "import sys; print('%d.%d.%d' % sys.version_info[:3])"
    $candidates = @(
        @{ Exe = "python"; Args = @("-c", $verExpr) },
        @{ Exe = "py"; Args = @("-3", "-c", $verExpr) }
    )
    foreach ($cand in $candidates) {
        $cmd = Get-Command $cand.Exe -ErrorAction SilentlyContinue
        if ($null -eq $cmd) {
            continue
        }
        $output = ""
        $prevEap = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            $output = (& $cmd.Source @($cand.Args) 2>$null | Select-Object -First 1)
        } catch {
            continue
        } finally {
            $ErrorActionPreference = $prevEap
        }
        if ($LASTEXITCODE -eq 0 -and -not [string]::IsNullOrWhiteSpace($output)) {
            $parts = $output.Trim().Split(".")
            if ($parts.Length -ge 2) {
                $major = 0
                $minor = 0
                if ([int]::TryParse($parts[0], [ref]$major) -and [int]::TryParse($parts[1], [ref]$minor)) {
                    return @{
                        Exe = $cmd.Source
                        Version = $output.Trim()
                        Major = $major
                        Minor = $minor
                    }
                }
            }
        }
    }
    return $null
}

Write-Host "NEXUS AI Quantitative Trading Terminal - Windows Setup" -ForegroundColor Cyan
Write-Host "Repository: $RepoRoot"

Write-Section "1. Prerequisite Checks"
$missingRequired = $false

# Windows OS check
$isWindowsHost = ($env:OS -eq "Windows_NT") -or ([System.Environment]::OSVersion.Platform -eq [System.PlatformID]::Win32NT)
if ($isWindowsHost) {
    Write-Ok "Windows OS detected ($([System.Environment]::OSVersion.VersionString))"
} else {
    Write-Fail "This setup script targets Windows hosts. Current OS is not Windows."
    exit 1
}

# Python 3.11+
$pyInfo = Get-PythonVersionInfo
if ($null -eq $pyInfo) {
    Write-Fail "Python 3.11+ not found in PATH. Install from https://www.python.org/downloads/windows/"
    $missingRequired = $true
} elseif ($pyInfo.Major -gt 3 -or ($pyInfo.Major -eq 3 -and $pyInfo.Minor -ge 11)) {
    Write-Ok "Python $($pyInfo.Version) ($($pyInfo.Exe))"
} else {
    Write-Fail "Python 3.11+ required, found $($pyInfo.Version)."
    $missingRequired = $true
}

# uv
$uvCmd = Get-Command "uv" -ErrorAction SilentlyContinue
if ($null -eq $uvCmd) {
    Write-Fail "uv not found in PATH. Install with: winget install --id=astral-sh.uv -e"
    $missingRequired = $true
} else {
    $uvVer = (& $uvCmd.Source --version 2>$null | Select-Object -First 1)
    Write-Ok "uv found ($uvVer)"
}

# Node.js 22+
$nodeCmd = Get-Command "node" -ErrorAction SilentlyContinue
if ($null -eq $nodeCmd) {
    Write-Fail "Node.js 22+ not found in PATH. Install Node.js 22 LTS from https://nodejs.org/"
    $missingRequired = $true
} else {
    $nodeVerRaw = (& $nodeCmd.Source --version 2>$null | Select-Object -First 1)
    $nodeClean = ""
    if (-not [string]::IsNullOrWhiteSpace($nodeVerRaw)) {
        $nodeClean = $nodeVerRaw.Trim().TrimStart("v")
    }
    $nodeMajor = 0
    if ($nodeClean -ne "" -and [int]::TryParse($nodeClean.Split(".")[0], [ref]$nodeMajor) -and $nodeMajor -ge 22) {
        Write-Ok "Node.js $nodeVerRaw ($($nodeCmd.Source))"
    } else {
        Write-Fail "Node.js 22+ required, found $nodeVerRaw."
        $missingRequired = $true
    }
}

# pnpm
$pnpmCmd = Get-Command "pnpm" -ErrorAction SilentlyContinue
if ($null -eq $pnpmCmd) {
    Write-Fail "pnpm not found in PATH. Install with: corepack enable; corepack prepare pnpm@latest --activate"
    $missingRequired = $true
} else {
    $pnpmVer = (& $pnpmCmd.Source --version 2>$null | Select-Object -First 1)
    Write-Ok "pnpm $pnpmVer ($($pnpmCmd.Source))"
}

if ($missingRequired) {
    Write-Host ""
    Write-Fail "Setup aborted: install the missing required tools above and re-run setup.ps1."
    exit 1
}

# Environment file creation (never overwrite existing .env)
Write-Section "2. Environment Configuration"
if (Test-Path -LiteralPath $EnvPath -PathType Leaf) {
    Write-Ok "Existing .env detected (preserved; never overwritten)."
} elseif (Test-Path -LiteralPath $EnvExamplePath -PathType Leaf) {
    Copy-Item -LiteralPath $EnvExamplePath -Destination $EnvPath
    Write-Ok "Created .env from .env.example. Live modes remain locked by default."
} else {
    Write-Fail ".env.example not found at $EnvExamplePath"
    exit 1
}

# Ensure runtime directories exist
foreach ($dir in @($RunDir, $LogsDir, $BackupsDir, (Join-Path (Join-Path $BackendDir "data") "models"))) {
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
}
Write-Ok "Runtime directories verified (data\run, data\logs, backups)."

# Optional integrations (warn cleanly; never abort setup)
Write-Section "3. Optional Host Services"
$configuredMt5 = $env:MT5_TERMINAL_PATH
if ([string]::IsNullOrWhiteSpace($configuredMt5)) {
    $configuredMt5 = Get-DotEnvPathValue -FilePath $EnvPath -Key "MT5_TERMINAL_PATH"
}
$mt5Found = Find-MT5Terminal -ConfiguredPath $configuredMt5
if ($mt5Found -ne "") {
    Write-Ok "MetaTrader 5 terminal found: $mt5Found"
} else {
    Write-Warn "MetaTrader 5 (terminal64.exe) not found in common locations."
    Write-Warn "BACKTEST mode works without MT5. Set MT5_TERMINAL_PATH in .env later for DEMO mode."
}

$nineRouterHost = "127.0.0.1"
$nineRouterPort = 20128
if (Test-TcpPort -HostName $nineRouterHost -Port $nineRouterPort -TimeoutMs 1500) {
    Write-Ok "NineRouter LLM gateway reachable at ${nineRouterHost}:${nineRouterPort}"
} else {
    Write-Warn "NineRouter LLM gateway not reachable at ${nineRouterHost}:${nineRouterPort}."
    Write-Warn "Deterministic engines and setup still work; start NineRouter before LLM agent chats."
}

# Backend dependencies and migrations
Write-Section "4. Backend Setup (uv + Alembic)"
Push-Location $BackendDir
try {
    Write-Host "Running: uv sync"
    & $uvCmd.Source sync
    if ($LASTEXITCODE -ne 0) {
        throw "uv sync failed with exit code $LASTEXITCODE"
    }
    Write-Ok "Backend dependencies synced."

    Write-Host "Running: uv run alembic upgrade head"
    & $uvCmd.Source run alembic upgrade head
    if ($LASTEXITCODE -ne 0) {
        throw "alembic upgrade head failed with exit code $LASTEXITCODE"
    }
    Write-Ok "Database schema migrated to head."

    # Seed sample synthetic market data if Parquet dir missing or has zero .parquet files
    $parquetRaw = Get-DotEnvPathValue -FilePath $EnvPath -Key "NEXUS_PARQUET_DIR"
    $parquetDir = Resolve-BackendDataDir -RawPath $parquetRaw -DefaultRelative "data/market"
    $hasParquet = $false
    if (Test-Path -LiteralPath $parquetDir -PathType Container) {
        $parquetFiles = @(Get-ChildItem -LiteralPath $parquetDir -Filter "*.parquet" -Recurse -File -ErrorAction SilentlyContinue)
        $hasParquet = ($parquetFiles.Count -gt 0)
    }
    if (-not $hasParquet) {
        if (Test-Path -LiteralPath $SeedScriptPath -PathType Leaf) {
            Write-Host "No Parquet datasets found in $parquetDir. Seeding synthetic seed data..."
            & $uvCmd.Source run python $SeedScriptPath
            if ($LASTEXITCODE -ne 0) {
                throw "seed_sample_market_data.py failed with exit code $LASTEXITCODE"
            }
            Write-Ok "Synthetic market seed data generated (NOT live broker data)."
        } else {
            Write-Warn "Seed script missing at $SeedScriptPath; skipping market seed."
        }
    } else {
        Write-Ok "Market Parquet data already present ($parquetDir)."
    }

    # Generate virtual office assets if manifest.json is missing
    if (-not (Test-Path -LiteralPath $OfficeManifestPath -PathType Leaf)) {
        if (Test-Path -LiteralPath $OfficeAssetsScriptPath -PathType Leaf) {
            Write-Host "Virtual Office manifest.json missing. Generating procedural assets..."
            & $uvCmd.Source run python $OfficeAssetsScriptPath
            if ($LASTEXITCODE -ne 0) {
                throw "generate_office_assets.py failed with exit code $LASTEXITCODE"
            }
            Write-Ok "Virtual Office assets generated."
        } else {
            Write-Warn "Office asset script missing at $OfficeAssetsScriptPath; skipping."
        }
    } else {
        Write-Ok "Virtual Office assets already present (manifest.json found)."
    }
} finally {
    Pop-Location
}

# Frontend install and production build
Write-Section "5. Frontend Setup (pnpm install + build)"
Push-Location $FrontendDir
try {
    Write-Host "Running: pnpm install --frozen-lockfile"
    & $pnpmCmd.Source install --frozen-lockfile
    if ($LASTEXITCODE -ne 0) {
        throw "pnpm install --frozen-lockfile failed with exit code $LASTEXITCODE"
    }
    Write-Ok "Frontend dependencies installed."

    Write-Host "Running: pnpm build"
    & $pnpmCmd.Source build
    if ($LASTEXITCODE -ne 0) {
        throw "pnpm build failed with exit code $LASTEXITCODE"
    }
    Write-Ok "Frontend production build complete."
} finally {
    Pop-Location
}

Write-Section "Setup Complete"
Write-Host "Safety note: NEXUS defaults to BACKTEST mode. Live trading remains locked." -ForegroundColor Green
Write-Host "Next steps:"
Write-Host "  1. Start the interactive launcher:  .\scripts\windows\launcher.ps1"
Write-Host "  2. Or start directly (safe default): .\scripts\windows\start.ps1"
Write-Host "  3. Check status anytime:             .\scripts\windows\status.ps1"
Write-Host ""
