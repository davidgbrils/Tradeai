<#
.SYNOPSIS
    Runs NEXUS backend, frontend, and optional Playwright E2E test suites.
.DESCRIPTION
    Defaults to -Backend and -Frontend when no switches are provided.
    -Backend runs `uv run pytest -v` in backend\.
    -Frontend runs `pnpm vitest run` and `pnpm tsc --noEmit` in frontend\.
    -E2E runs `pnpm exec playwright test` in frontend\.
    -All runs all three suites.
.PARAMETER Backend
    Run backend pytest suite.
.PARAMETER Frontend
    Run frontend unit tests (Vitest) and TypeScript typecheck.
.PARAMETER E2E
    Run Playwright E2E tests.
.PARAMETER All
    Run Backend, Frontend, and E2E suites.
#>
[CmdletBinding()]
param(
    [switch]$Backend,
    [switch]$Frontend,
    [switch]$E2E,
    [switch]$All
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ($All) {
    $runBackend = $true
    $runFrontend = $true
    $runE2E = $true
} elseif (-not $Backend -and -not $Frontend -and -not $E2E) {
    $runBackend = $true
    $runFrontend = $true
    $runE2E = $false
} else {
    $runBackend = [bool]$Backend
    $runFrontend = [bool]$Frontend
    $runE2E = [bool]$E2E
}

$RepoRoot = (Resolve-Path (Join-Path (Join-Path $PSScriptRoot "..") "..")).Path
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"

$results = New-Object System.Collections.Generic.List[object]

function Write-Section {
    param([string]$Title)
    Write-Host ""
    Write-Host "=== $Title ===" -ForegroundColor Cyan
}

function Add-SuiteResult {
    param(
        [string]$Name,
        [int]$ExitCode
    )
    $statusText = "PASS"
    if ($ExitCode -ne 0) {
        $statusText = "FAIL"
    }
    $results.Add([PSCustomObject]@{
        Suite = $Name
        Status = $statusText
        ExitCode = $ExitCode
    })
}

if ($runBackend) {
    Write-Section "Backend Tests (uv run pytest -v)"
    $uvCmd = Get-Command "uv" -ErrorAction SilentlyContinue
    if ($null -eq $uvCmd) {
        Write-Host "[FAIL] uv not found in PATH." -ForegroundColor Red
        Add-SuiteResult -Name "Backend pytest" -ExitCode 1
    } else {
        Push-Location $BackendDir
        try {
            & $uvCmd.Source run pytest -v
            Add-SuiteResult -Name "Backend pytest" -ExitCode $LASTEXITCODE
        } finally {
            Pop-Location
        }
    }
}

if ($runFrontend -or $runE2E) {
    $pnpmCmd = Get-Command "pnpm" -ErrorAction SilentlyContinue
    if ($null -eq $pnpmCmd) {
        Write-Host "[FAIL] pnpm not found in PATH." -ForegroundColor Red
        if ($runFrontend) {
            Add-SuiteResult -Name "Frontend vitest" -ExitCode 1
            Add-SuiteResult -Name "Frontend tsc" -ExitCode 1
        }
        if ($runE2E) {
            Add-SuiteResult -Name "Frontend E2E" -ExitCode 1
        }
    } else {
        Push-Location $FrontendDir
        try {
            if ($runFrontend) {
                Write-Section "Frontend Unit Tests (pnpm vitest run)"
                & $pnpmCmd.Source vitest run
                Add-SuiteResult -Name "Frontend vitest" -ExitCode $LASTEXITCODE

                Write-Section "Frontend Typecheck (pnpm tsc --noEmit)"
                & $pnpmCmd.Source tsc --noEmit
                Add-SuiteResult -Name "Frontend tsc" -ExitCode $LASTEXITCODE
            }

            if ($runE2E) {
                Write-Section "Frontend E2E Tests (pnpm exec playwright test)"
                & $pnpmCmd.Source exec playwright test
                $e2eExit = $LASTEXITCODE
                if ($e2eExit -ne 0) {
                    Write-Host "[INFO] If Chromium is missing, run: pnpm exec playwright install chromium" -ForegroundColor Yellow
                }
                Add-SuiteResult -Name "Frontend E2E" -ExitCode $e2eExit
            }
        } finally {
            Pop-Location
        }
    }
}

Write-Section "Test Summary"
$failedCount = 0
foreach ($item in $results) {
    $color = "Green"
    if ($item.ExitCode -ne 0) {
        $color = "Red"
        $failedCount = $failedCount + 1
    }
    Write-Host ("  {0,-18} {1} (exit {2})" -f $item.Suite, $item.Status, $item.ExitCode) -ForegroundColor $color
}

if ($failedCount -gt 0) {
    exit 1
}
exit 0
