<#
.SYNOPSIS
    Validates and restores a NEXUS backup created by backup.ps1.
.DESCRIPTION
    Verifies backup_manifest.json and SHA-256 checksums for every file, refuses
    to overwrite a running backend database, saves a safety pre-restore snapshot,
    validates the backup SQLite file with PRAGMA integrity_check, removes stale
    -wal/-shm sidecar files, atomically restores nexus.db, and re-verifies
    PRAGMA integrity_check on the restored database.
.PARAMETER BackupPath
    Path to the backup directory containing backup_manifest.json.
.PARAMETER Force
    Skip the interactive confirmation prompt.
.PARAMETER RestoreSecrets
    Also restore secret files if present in the backup (triggers warning).
.PARAMETER Port
    Backend port checked to ensure the service is stopped (default: 8000).
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BackupPath,
    [switch]$Force,
    [switch]$RestoreSecrets,
    [ValidateRange(1, 65535)]
    [int]$Port = 8000
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path (Join-Path $PSScriptRoot "..") "..")).Path
$BackendDir = Join-Path $RepoRoot "backend"
$EnvPath = Join-Path $RepoRoot ".env"
$RunDir = Join-Path (Join-Path $RepoRoot "data") "run"
$BackendPidFile = Join-Path $RunDir "backend.pid"
$BackendPortFile = Join-Path $RunDir "backend.port"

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

function Assert-SafeRelativePath {
    param([string]$RelPath)
    if ([string]::IsNullOrWhiteSpace($RelPath)) {
        throw "Empty relative path in backup_manifest.json."
    }
    if ($RelPath.StartsWith("/") -or $RelPath.StartsWith("\") -or $RelPath.Contains(":")) {
        throw "Unsafe absolute path in backup_manifest.json: $RelPath"
    }
    $segments = $RelPath.Replace('\', '/').Split('/')
    foreach ($seg in $segments) {
        if ($seg -eq "..") {
            throw "Unsafe path traversal in backup_manifest.json: $RelPath"
        }
    }
}

function Invoke-SqliteCheck {
    param(
        $PyRunner,
        [string]$SqliteFile
    )
    $tmpPy = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), "nexus_sqlite_check_$([Guid]::NewGuid().ToString('N')).py")
    $pyCode = @'
import sqlite3
import sys
from pathlib import Path

db_path = Path(sys.argv[1]).resolve()
if not db_path.exists():
    sys.stderr.write("SQLite file not found: " + str(db_path) + "\n")
    sys.exit(2)
uri = db_path.as_uri() + "?mode=ro"
conn = sqlite3.connect(uri, uri=True, timeout=10.0)
try:
    row = conn.execute("PRAGMA integrity_check;").fetchone()
    if not row or str(row[0]).lower() != "ok":
        sys.stderr.write("PRAGMA integrity_check failed: " + str(row) + "\n")
        sys.exit(3)
    print("INTEGRITY_OK")
finally:
    conn.close()
'@
    $prevEap = $ErrorActionPreference
    try {
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($tmpPy, $pyCode, $utf8NoBom)
        $pyArgs = @($PyRunner.PrefixArgs) + @($tmpPy, $SqliteFile)
        $ErrorActionPreference = "Continue"
        $out = (& $pyRunner.Exe @pyArgs 2>&1)
        $pyExit = $LASTEXITCODE
        $ErrorActionPreference = $prevEap
        if ($pyExit -ne 0) {
            throw "SQLite integrity check failed for ${SqliteFile}: $out"
        }
    } finally {
        $ErrorActionPreference = $prevEap
        Remove-Item -LiteralPath $tmpPy -ErrorAction SilentlyContinue
    }
}

function Save-SafetySnapshot {
    param(
        $PyRunner,
        [string]$DbPath,
        [string]$ModelsDir
    )
    $snapDir = Join-Path (Join-Path $RepoRoot "backups") ("pre-restore-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
    New-Item -ItemType Directory -Path $snapDir -Force | Out-Null

    if (Test-Path -LiteralPath $DbPath -PathType Leaf) {
        $snapDb = Join-Path (Join-Path $snapDir "database") "nexus.db"
        New-Item -ItemType Directory -Path (Split-Path -Path $snapDb -Parent) -Force | Out-Null
        $tmpPy = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), "nexus_prerestore_bak_$([Guid]::NewGuid().ToString('N')).py")
        $pyCode = @'
import sqlite3
import sys
from pathlib import Path

src = Path(sys.argv[1]).resolve()
dst = Path(sys.argv[2]).resolve()
src_conn = sqlite3.connect(str(src), timeout=15.0)
dst_conn = sqlite3.connect(str(dst))
try:
    src_conn.backup(dst_conn)
    dst_conn.commit()
finally:
    dst_conn.close()
    src_conn.close()
print("SNAPSHOT_OK")
'@
        $prevEap = $ErrorActionPreference
        try {
            $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
            [System.IO.File]::WriteAllText($tmpPy, $pyCode, $utf8NoBom)
            $pyArgs = @($PyRunner.PrefixArgs) + @($tmpPy, $DbPath, $snapDb)
            $ErrorActionPreference = "Continue"
            $out = (& $pyRunner.Exe @pyArgs 2>&1)
            $pyExit = $LASTEXITCODE
            $ErrorActionPreference = $prevEap
            if ($pyExit -ne 0) {
                throw "Failed to create safety pre-restore DB snapshot: $out"
            }
        } finally {
            $ErrorActionPreference = $prevEap
            Remove-Item -LiteralPath $tmpPy -ErrorAction SilentlyContinue
        }
    }

    if (Test-Path -LiteralPath $ModelsDir -PathType Container) {
        $snapModels = Join-Path $snapDir "models"
        Copy-Item -LiteralPath $ModelsDir -Destination $snapModels -Recurse -Force
    }
    return $snapDir
}

# 1. Resolve and validate backup directory and manifest
if (-not (Test-Path -LiteralPath $BackupPath -PathType Container)) {
    Write-Fail "Backup directory not found: $BackupPath"
    exit 1
}
$resolvedBackup = (Resolve-Path -LiteralPath $BackupPath).Path
$manifestPath = Join-Path $resolvedBackup "backup_manifest.json"
if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
    Write-Fail "backup_manifest.json not found in $resolvedBackup"
    exit 1
}

$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($null -eq $manifest -or $null -eq $manifest.PSObject.Properties["files"]) {
    Write-Fail "backup_manifest.json is missing required 'files' list."
    exit 1
}
$manifestFiles = @($manifest.files)
if ($manifestFiles.Count -eq 0) {
    Write-Fail "backup_manifest.json contains no files."
    exit 1
}

Write-Host "=== NEXUS Restore ===" -ForegroundColor Cyan
Write-Host "Source: $resolvedBackup"

# 2. Refuse to overwrite a running backend database
if (-not $PSBoundParameters.ContainsKey("Port")) {
    $savedPort = Read-IntFile -Path $BackendPortFile
    if ($null -ne $savedPort) {
        $Port = $savedPort
    }
}
$bePid = Read-IntFile -Path $BackendPidFile
if ($null -ne $bePid -and $null -ne (Get-Process -Id $bePid -ErrorAction SilentlyContinue)) {
    Write-Fail "Backend is still running (PID $bePid). Stop it first with: .\scripts\windows\stop.ps1 -BackendOnly"
    exit 1
}
try {
    $resp = Invoke-WebRequest -Uri "http://127.0.0.1:${Port}/api/v1/health" -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
    if ($resp.StatusCode -eq 200) {
        Write-Fail "A NEXUS backend is responding on http://127.0.0.1:${Port}/api/v1/health. Stop it before restoring."
        exit 1
    }
} catch {
    # Expected when backend is stopped
}
Write-Ok "Confirmed backend is stopped."

# 3. Verify SHA-256 checksums for every file listed in manifest
Write-Host "Verifying SHA-256 checksums for $($manifestFiles.Count) file(s)..."
foreach ($entry in $manifestFiles) {
    $rel = [string]$entry.path
    Assert-SafeRelativePath -RelPath $rel
    $fullFile = Join-Path $resolvedBackup ($rel.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
    if (-not (Test-Path -LiteralPath $fullFile -PathType Leaf)) {
        Write-Fail "Missing backup file: $rel"
        exit 1
    }
    $actualHash = (Get-FileHash -LiteralPath $fullFile -Algorithm SHA256).Hash.ToLowerInvariant()
    $expectedHash = ([string]$entry.sha256).ToLowerInvariant()
    if ($actualHash -ne $expectedHash) {
        Write-Fail "SHA-256 mismatch for $rel (expected $expectedHash, got $actualHash)."
        exit 1
    }
}
Write-Ok "All SHA-256 checksums verified."

# 4. Require Python and pre-validate backup SQLite DB integrity
$pyRunner = Resolve-PythonRunner
if ($null -eq $pyRunner) {
    Write-Fail "Python not found. Install Python 3.11+ or run .\scripts\windows\setup.ps1 first."
    exit 1
}

$backupDbEntry = $manifestFiles | Where-Object { $_.category -eq "database" } | Select-Object -First 1
if ($null -ne $backupDbEntry) {
    $backupDbPath = Join-Path $resolvedBackup (([string]$backupDbEntry.path).Replace('/', [System.IO.Path]::DirectorySeparatorChar))
    Invoke-SqliteCheck -PyRunner $pyRunner -SqliteFile $backupDbPath
    Write-Ok "Backup SQLite DB passed pre-restore PRAGMA integrity_check."
}

# 5. Interactive confirmation unless -Force
if (-not $Force) {
    Write-Host ""
    $answer = Read-Host "Restore backup '$resolvedBackup' over current NEXUS data? Type YES to continue"
    if ($answer -ne "YES") {
        Write-Host "Restore cancelled." -ForegroundColor Yellow
        exit 0
    }
}

$targetDbPath = Resolve-BackendDataPath -RawPath (Get-DotEnvPathValue -FilePath $EnvPath -Key "NEXUS_DB_PATH") -DefaultRelative "data/nexus.db"
$targetModelsDir = Resolve-BackendDataPath -RawPath (Get-DotEnvPathValue -FilePath $EnvPath -Key "NEXUS_MODELS_DIR") -DefaultRelative "data/models"
$targetMarketDir = Resolve-BackendDataPath -RawPath (Get-DotEnvPathValue -FilePath $EnvPath -Key "NEXUS_PARQUET_DIR") -DefaultRelative "data/market"

# 6. Save safety pre-restore snapshot
$snapshotDir = Save-SafetySnapshot -PyRunner $pyRunner -DbPath $targetDbPath -ModelsDir $targetModelsDir
Write-Ok "Safety pre-restore snapshot saved: $snapshotDir"

# 7. Restore SQLite DB safely + remove stale -wal/-shm + verify PRAGMA integrity_check
if ($null -ne $backupDbEntry) {
    $backupDbPath = Join-Path $resolvedBackup (([string]$backupDbEntry.path).Replace('/', [System.IO.Path]::DirectorySeparatorChar))
    $targetDbDir = Split-Path -Path $targetDbPath -Parent
    if (-not (Test-Path -LiteralPath $targetDbDir -PathType Container)) {
        New-Item -ItemType Directory -Path $targetDbDir -Force | Out-Null
    }
    $tmpTarget = "${targetDbPath}.restore_tmp"
    Copy-Item -LiteralPath $backupDbPath -Destination $tmpTarget -Force

    foreach ($suffix in @("-wal", "-shm")) {
        $sidecar = "${targetDbPath}${suffix}"
        if (Test-Path -LiteralPath $sidecar -PathType Leaf) {
            Remove-Item -LiteralPath $sidecar -Force
            Write-Ok "Removed stale sidecar file: $sidecar"
        }
    }

    Move-Item -LiteralPath $tmpTarget -Destination $targetDbPath -Force
    Invoke-SqliteCheck -PyRunner $pyRunner -SqliteFile $targetDbPath
    Write-Ok "Restored SQLite DB verified (PRAGMA integrity_check = ok): $targetDbPath"
}

# 8. Restore models and market data files listed in manifest
foreach ($entry in $manifestFiles) {
    $cat = [string]$entry.category
    if ($cat -ne "models" -and $cat -ne "market") {
        continue
    }
    $rel = [string]$entry.path
    $prefix = "${cat}/"
    if (-not $rel.StartsWith($prefix)) {
        continue
    }
    $subRel = $rel.Substring($prefix.Length)
    $srcPath = Join-Path $resolvedBackup ($rel.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
    $baseDest = $targetModelsDir
    if ($cat -eq "market") {
        $baseDest = $targetMarketDir
    }
    $dstPath = Join-Path $baseDest ($subRel.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
    $dstParent = Split-Path -Path $dstPath -Parent
    if (-not (Test-Path -LiteralPath $dstParent -PathType Container)) {
        New-Item -ItemType Directory -Path $dstParent -Force | Out-Null
    }
    Copy-Item -LiteralPath $srcPath -Destination $dstPath -Force
}

$restoredModels = @($manifestFiles | Where-Object { $_.category -eq "models" }).Count
$restoredMarket = @($manifestFiles | Where-Object { $_.category -eq "market" }).Count
if ($restoredModels -gt 0) {
    Write-Ok "Restored $restoredModels model file(s) to $targetModelsDir"
}
if ($restoredMarket -gt 0) {
    Write-Ok "Restored $restoredMarket market data file(s) to $targetMarketDir"
}

# 9. Secrets are never restored silently
$secretEntries = @($manifestFiles | Where-Object { $_.category -eq "secret" })
if ($secretEntries.Count -gt 0) {
    if ($RestoreSecrets) {
        Write-Warn "SECURITY WARNING: -RestoreSecrets specified. Restoring secret files..."
        $secretDestMap = @{
            "secrets/root.env" = $EnvPath
            "secrets/backend.env" = (Join-Path $BackendDir ".env")
            "secrets/api_token" = (Join-Path (Join-Path $BackendDir "data") ".api_token")
            "secrets/nexus.key" = (Join-Path (Join-Path $BackendDir "data") ".nexus.key")
            "secrets/secrets.enc" = (Join-Path (Join-Path $BackendDir "data") "secrets.enc")
        }
        foreach ($se in $secretEntries) {
            $sRel = [string]$se.path
            if ($secretDestMap.ContainsKey($sRel)) {
                $srcSec = Join-Path $resolvedBackup ($sRel.Replace('/', [System.IO.Path]::DirectorySeparatorChar))
                $dstSec = $secretDestMap[$sRel]
                $dstSecDir = Split-Path -Path $dstSec -Parent
                if (-not (Test-Path -LiteralPath $dstSecDir -PathType Container)) {
                    New-Item -ItemType Directory -Path $dstSecDir -Force | Out-Null
                }
                Copy-Item -LiteralPath $srcSec -Destination $dstSec -Force
                Write-Warn "Restored secret file: $dstSec"
            }
        }
    } else {
        Write-Warn "Backup contains $($secretEntries.Count) secret file(s), skipped (pass -RestoreSecrets to restore them)."
    }
}

Write-Host ""
Write-Host "Restore complete. Safety snapshot remains at: $snapshotDir" -ForegroundColor Green
Write-Host "You can start NEXUS again with: .\scripts\windows\start.ps1"
