<#
.SYNOPSIS
    Creates a consistent, checksummed backup of NEXUS state and data.
.DESCRIPTION
    Creates backups\nexus-backup-yyyyMMdd-HHmmss\ (or custom -Destination).
    Uses Python sqlite3.Connection.backup() for a safe hot WAL backup of
    backend\data\nexus.db (never raw Copy-Item on an active WAL DB). Copies
    backend\data\models\ (if present) and backend\data\market\ (included by
    default or with -IncludeMarketData; disable with -ExcludeMarketData or
    -IncludeMarketData:$false). Generates backup_manifest.json with SHA-256
    checksums and redacted metadata. Explicitly excludes raw .env and secret
    files unless -IncludeSecrets is passed.
.PARAMETER Destination
    Optional backup root directory (defaults to <repo>\backups).
.PARAMETER IncludeMarketData
    Include backend\data\market\ Parquet datasets (enabled by default).
.PARAMETER ExcludeMarketData
    Skip backend\data\market\ Parquet datasets to save disk space.
.PARAMETER IncludeSecrets
    Explicitly include .env and secret files (NOT recommended; triggers warning).
#>
[CmdletBinding()]
param(
    [string]$Destination = "",
    [switch]$IncludeMarketData,
    [switch]$ExcludeMarketData,
    [switch]$IncludeSecrets
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path (Join-Path $PSScriptRoot "..") "..")).Path
$BackendDir = Join-Path $RepoRoot "backend"
$EnvPath = Join-Path $RepoRoot ".env"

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

function Get-DotEnvConfiguredKeys {
    param([string]$FilePath)
    $configured = New-Object System.Collections.Generic.List[string]
    if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
        return @()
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
        $k = $line.Substring(0, $eqIdx).Trim()
        $v = $line.Substring($eqIdx + 1).Trim()
        if ($v -ne "") {
            $configured.Add($k)
        }
    }
    return @($configured | Sort-Object -Unique)
}

function Resolve-BackendDataPath {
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

function Resolve-PythonRunner {
    $venvPy = Join-Path (Join-Path (Join-Path $BackendDir ".venv") "Scripts") "python.exe"
    if (Test-Path -LiteralPath $venvPy -PathType Leaf) {
        return @{ Exe = $venvPy; PrefixArgs = @() }
    }
    $pyCmd = Get-Command "python" -ErrorAction SilentlyContinue
    if ($null -ne $pyCmd) {
        return @{ Exe = $pyCmd.Source; PrefixArgs = @() }
    }
    $pyLauncher = Get-Command "py" -ErrorAction SilentlyContinue
    if ($null -ne $pyLauncher) {
        return @{ Exe = $pyLauncher.Source; PrefixArgs = @("-3") }
    }
    $uvCmd = Get-Command "uv" -ErrorAction SilentlyContinue
    if ($null -ne $uvCmd) {
        return @{ Exe = $uvCmd.Source; PrefixArgs = @("run", "--directory", $BackendDir, "python") }
    }
    return $null
}

function Get-RelativePosixPath {
    param(
        [string]$BaseDir,
        [string]$FullPath
    )
    $baseClean = [System.IO.Path]::GetFullPath($BaseDir).TrimEnd([char[]]@('\', '/'))
    $fullClean = [System.IO.Path]::GetFullPath($FullPath)
    if ($fullClean.StartsWith($baseClean, [System.StringComparison]::OrdinalIgnoreCase)) {
        return $fullClean.Substring($baseClean.Length).TrimStart([char[]]@('\', '/')).Replace('\', '/')
    }
    throw "Path escapes backup directory: $FullPath"
}

function Add-DirectoryToBackup {
    param(
        [string]$SourceDir,
        [string]$TargetDir,
        [string]$BackupRoot,
        [string]$Category,
        [System.Collections.Generic.List[object]]$ManifestFiles
    )
    if (-not (Test-Path -LiteralPath $SourceDir -PathType Container)) {
        return 0
    }
    $items = @(Get-ChildItem -LiteralPath $SourceDir -Recurse -File -ErrorAction SilentlyContinue)
    $copiedCount = 0
    foreach ($item in $items) {
        $relInside = Get-RelativePosixPath -BaseDir $SourceDir -FullPath $item.FullName
        $destPath = Join-Path $TargetDir ($relInside.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
        $destParent = Split-Path -Path $destPath -Parent
        if (-not (Test-Path -LiteralPath $destParent -PathType Container)) {
            New-Item -ItemType Directory -Path $destParent -Force | Out-Null
        }
        Copy-Item -LiteralPath $item.FullName -Destination $destPath -Force
        $hashObj = Get-FileHash -LiteralPath $destPath -Algorithm SHA256
        $relBackup = Get-RelativePosixPath -BaseDir $BackupRoot -FullPath $destPath
        $ManifestFiles.Add([PSCustomObject]@{
            path = $relBackup
            category = $Category
            size_bytes = [int64](Get-Item -LiteralPath $destPath).Length
            sha256 = $hashObj.Hash.ToLowerInvariant()
        })
        $copiedCount = $copiedCount + 1
    }
    return $copiedCount
}

# Resolve market data flag (default: included unless excluded)
if ($ExcludeMarketData) {
    $copyMarketData = $false
} elseif ($PSBoundParameters.ContainsKey("IncludeMarketData")) {
    $copyMarketData = [bool]$IncludeMarketData
} else {
    $copyMarketData = $true
}

$backupBaseDir = $Destination
if ([string]::IsNullOrWhiteSpace($backupBaseDir)) {
    $backupBaseDir = Join-Path $RepoRoot "backups"
}
$timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backupName = "nexus-backup-$timestamp"
$backupDir = Join-Path $backupBaseDir $backupName

if (Test-Path -LiteralPath $backupDir) {
    Write-Fail "Backup destination already exists: $backupDir"
    exit 1
}

$pyRunner = Resolve-PythonRunner
if ($null -eq $pyRunner) {
    Write-Fail "Python not found. Install Python 3.11+ or run .\scripts\windows\setup.ps1 first."
    exit 1
}

$dbPath = Resolve-BackendDataPath -RawPath (Get-DotEnvPathValue -FilePath $EnvPath -Key "NEXUS_DB_PATH") -DefaultRelative "data/nexus.db"
$modelsDir = Resolve-BackendDataPath -RawPath (Get-DotEnvPathValue -FilePath $EnvPath -Key "NEXUS_MODELS_DIR") -DefaultRelative "data/models"
$marketDir = Resolve-BackendDataPath -RawPath (Get-DotEnvPathValue -FilePath $EnvPath -Key "NEXUS_PARQUET_DIR") -DefaultRelative "data/market"

New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
$manifestFiles = New-Object System.Collections.Generic.List[object]

Write-Host "=== NEXUS Backup ===" -ForegroundColor Cyan
Write-Host "Target: $backupDir"

# 1. Safe hot SQLite WAL backup using sqlite3.Connection.backup()
$dbBackedUp = $false
$dbIntegrity = "skipped"
$dbTables = 0
if (Test-Path -LiteralPath $dbPath -PathType Leaf) {
    $dbDestDir = Join-Path $backupDir "database"
    $dbDestFile = Join-Path $dbDestDir "nexus.db"
    New-Item -ItemType Directory -Path $dbDestDir -Force | Out-Null

    $tmpPy = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), "nexus_sqlite_backup_$([Guid]::NewGuid().ToString('N')).py")
    $pyCode = @'
import sqlite3
import sys
from pathlib import Path

src = Path(sys.argv[1]).resolve()
dst = Path(sys.argv[2]).resolve()
if not src.exists():
    sys.stderr.write("Source SQLite DB not found: " + str(src) + "\n")
    sys.exit(2)
dst.parent.mkdir(parents=True, exist_ok=True)
tmp = dst.with_suffix(dst.suffix + ".tmp")
if tmp.exists():
    tmp.unlink()
src_conn = sqlite3.connect(str(src), timeout=15.0)
dst_conn = sqlite3.connect(str(tmp))
try:
    src_conn.backup(dst_conn)
    dst_conn.commit()
    row = dst_conn.execute("PRAGMA integrity_check;").fetchone()
    if not row or str(row[0]).lower() != "ok":
        sys.stderr.write("Backup integrity check failed: " + str(row) + "\n")
        sys.exit(3)
    count_row = dst_conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
    ).fetchone()
    table_count = int(count_row[0]) if count_row else 0
finally:
    dst_conn.close()
    src_conn.close()
tmp.replace(dst)
print("OK tables=" + str(table_count))
'@
    $prevEap = $ErrorActionPreference
    try {
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($tmpPy, $pyCode, $utf8NoBom)
        $pyArgs = @($pyRunner.PrefixArgs) + @($tmpPy, $dbPath, $dbDestFile)
        $ErrorActionPreference = "Continue"
        $pyOut = (& $pyRunner.Exe @pyArgs 2>&1)
        $pyExit = $LASTEXITCODE
        $ErrorActionPreference = $prevEap
        if ($pyExit -ne 0) {
            Write-Fail "SQLite hot backup failed: $pyOut"
            exit 1
        }
        $dbText = ($pyOut | Out-String).Trim()
        if ($dbText -match "tables=(\d+)") {
            $dbTables = [int]$Matches[1]
        }
        $dbBackedUp = $true
        $dbIntegrity = "ok"
        $dbHash = (Get-FileHash -LiteralPath $dbDestFile -Algorithm SHA256).Hash.ToLowerInvariant()
        $manifestFiles.Add([PSCustomObject]@{
            path = "database/nexus.db"
            category = "database"
            size_bytes = [int64](Get-Item -LiteralPath $dbDestFile).Length
            sha256 = $dbHash
        })
        Write-Ok "SQLite DB backed up via sqlite3.Connection.backup() (integrity=ok, tables=$dbTables)."
    } finally {
        $ErrorActionPreference = $prevEap
        Remove-Item -LiteralPath $tmpPy -ErrorAction SilentlyContinue
    }
} else {
    Write-Warn "SQLite DB not found at $dbPath (skipping database backup)."
}

# 2. Models directory
$modelsCount = 0
if (Test-Path -LiteralPath $modelsDir -PathType Container) {
    $modelsCount = Add-DirectoryToBackup -SourceDir $modelsDir -TargetDir (Join-Path $backupDir "models") -BackupRoot $backupDir -Category "models" -ManifestFiles $manifestFiles
    Write-Ok "Models backed up ($modelsCount file(s))."
} else {
    Write-Host "[INFO] Models directory not present ($modelsDir); skipping."
}

# 3. Market Parquet directory (default on, or -IncludeMarketData)
$marketCount = 0
if ($copyMarketData) {
    if (Test-Path -LiteralPath $marketDir -PathType Container) {
        $marketCount = Add-DirectoryToBackup -SourceDir $marketDir -TargetDir (Join-Path $backupDir "market") -BackupRoot $backupDir -Category "market" -ManifestFiles $manifestFiles
        Write-Ok "Market data backed up ($marketCount file(s))."
    } else {
        Write-Host "[INFO] Market directory not present ($marketDir); skipping."
    }
} else {
    Write-Host "[INFO] Market data excluded per flag."
}

# 4. Secrets excluded by default unless -IncludeSecrets is explicitly set
$secretsCopied = 0
if ($IncludeSecrets) {
    Write-Host ""
    Write-Warn "SECURITY WARNING: -IncludeSecrets specified!"
    Write-Warn "This backup will contain plaintext/local secret material (.env / keys)."
    Write-Warn "Store this directory encrypted and offline. NEVER commit or upload it."
    $secretsDir = Join-Path $backupDir "secrets"
    $secretCandidates = @(
        @{ Source = $EnvPath; Name = "root.env" },
        @{ Source = (Join-Path $BackendDir ".env"); Name = "backend.env" },
        @{ Source = (Join-Path (Join-Path $BackendDir "data") ".api_token"); Name = "api_token" },
        @{ Source = (Join-Path (Join-Path $BackendDir "data") ".nexus.key"); Name = "nexus.key" },
        @{ Source = (Join-Path (Join-Path $BackendDir "data") "secrets.enc"); Name = "secrets.enc" }
    )
    foreach ($sc in $secretCandidates) {
        if (Test-Path -LiteralPath $sc.Source -PathType Leaf) {
            if (-not (Test-Path -LiteralPath $secretsDir -PathType Container)) {
                New-Item -ItemType Directory -Path $secretsDir -Force | Out-Null
            }
            $dstSecret = Join-Path $secretsDir $sc.Name
            Copy-Item -LiteralPath $sc.Source -Destination $dstSecret -Force
            $sHash = (Get-FileHash -LiteralPath $dstSecret -Algorithm SHA256).Hash.ToLowerInvariant()
            $manifestFiles.Add([PSCustomObject]@{
                path = "secrets/$($sc.Name)"
                category = "secret"
                size_bytes = [int64](Get-Item -LiteralPath $dstSecret).Length
                sha256 = $sHash
            })
            $secretsCopied = $secretsCopied + 1
        }
    }
    Write-Warn "Copied $secretsCopied secret file(s) into backup."
} else {
    Write-Ok "Raw .env and secret key files excluded from backup (safe default)."
}

# 5. Write redacted backup_manifest.json
$manifest = [PSCustomObject]@{
    schema_version = "1.0"
    created_at_utc = (Get-Date).ToUniversalTime().ToString("o")
    backup_name = $backupName
    repo_name = (Split-Path -Path $RepoRoot -Leaf)
    method = "sqlite3.Connection.backup"
    database_backed_up = $dbBackedUp
    database_integrity_check = $dbIntegrity
    database_table_count = $dbTables
    market_data_included = $copyMarketData
    secrets_included = [bool]$IncludeSecrets
    env_file_present = (Test-Path -LiteralPath $EnvPath -PathType Leaf)
    configured_env_keys_redacted = @(Get-DotEnvConfiguredKeys -FilePath $EnvPath)
    file_count = $manifestFiles.Count
    files = @($manifestFiles.ToArray())
}

$manifestPath = Join-Path $backupDir "backup_manifest.json"
$manifestJson = $manifest | ConvertTo-Json -Depth 6
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($manifestPath, $manifestJson, $utf8NoBom)
Write-Ok "Manifest written: $manifestPath ($($manifestFiles.Count) checksummed file(s))."
Write-Host ""
Write-Host "Backup complete: $backupDir" -ForegroundColor Green
