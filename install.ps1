# install.ps1 — copy Agent Cognition Skills into a Copilot skills directory.
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 [-Target <path>] [-Research] [-Converge]
#
# Default target: $HOME\.copilot\skills (user-global).
param(
    [string]$Target = (Join-Path $HOME '.copilot\skills'),
    [switch]$Research,
    [switch]$Converge
)

$ErrorActionPreference = 'Stop'

$skills = @('intent', 'goal', 'improve', 'record', 'learn')
if ($Research) {
    $skills += 'probe'
}
if ($Converge) {
    $skills += 'converge'
}
$src = $PSScriptRoot

foreach ($skill in $skills) {
    $skillSrc = Join-Path $src "$skill\SKILL.md"
    if (-not (Test-Path -LiteralPath $skillSrc -PathType Leaf)) {
        throw "Missing required skill file: $skillSrc. Installation not started."
    }
}

if (-not (Test-Path $Target)) {
    New-Item -ItemType Directory -Path $Target -Force | Out-Null
}

foreach ($skill in $skills) {
    $skillSrc = Join-Path $src "$skill\SKILL.md"
    $skillDst = Join-Path $Target $skill
    New-Item -ItemType Directory -Path $skillDst -Force | Out-Null
    Copy-Item $skillSrc (Join-Path $skillDst 'SKILL.md') -Force
    Write-Host "  installed: $skill"
}

# The Trail skill was renamed Record in v5.0.0; remove a stale installed copy (only if it is that skill).
$stale = Join-Path $Target 'trail\SKILL.md'
if ((Test-Path -LiteralPath $stale) -and (Select-String -LiteralPath $stale -Pattern '^name: trail$' -Quiet)) {
    Remove-Item -LiteralPath (Join-Path $Target 'trail') -Recurse -Force
    Write-Host "  removed: trail (renamed to record)"
}

# The Orient skill was renamed Learn in v6.0.0; remove a stale installed copy (only if it is that skill).
$stale = Join-Path $Target 'orient\SKILL.md'
if ((Test-Path -LiteralPath $stale) -and (Select-String -LiteralPath $stale -Pattern '^name: orient$' -Quiet)) {
    Remove-Item -LiteralPath (Join-Path $Target 'orient') -Recurse -Force
    Write-Host "  removed: orient (renamed to learn)"
}

# The Destination skill was renamed Goal in v7.0.0; remove a stale installed copy (only if it is that skill).
$staleDestination = Join-Path $Target 'destination\SKILL.md'
if ((Test-Path -LiteralPath $staleDestination) -and (Select-String -LiteralPath $staleDestination -Pattern '^name: destination$' -Quiet)) {
    Remove-Item -LiteralPath (Join-Path $Target 'destination') -Recurse -Force
    Write-Host "  removed: destination (renamed to goal)"
}

$principles = Join-Path $src 'PRINCIPLES.md'
if (Test-Path $principles) {
    Copy-Item $principles (Join-Path $Target 'PRINCIPLES.md') -Force
    Write-Host "  installed: PRINCIPLES.md"
}

# Record what was installed so a run can show which skill text governed it (EAOM LF-12).
$installed = [ordered]@{}
$files = @($skills | ForEach-Object { "$_/SKILL.md" })
if (Test-Path $principles) { $files += 'PRINCIPLES.md' }
$sha = [System.Security.Cryptography.SHA256]::Create()
foreach ($file in $files) {
    $bytes = [System.IO.File]::ReadAllBytes((Join-Path $Target $file))
    $hash = -join ($sha.ComputeHash($bytes) | ForEach-Object { $_.ToString('x2') })
    $installed[$file] = "sha256:$hash"
}
$sha.Dispose()
$source = 'unknown'
$dirty = $null
$git = Get-Command git -ErrorAction SilentlyContinue
if ($git) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $commit = & git -C $src rev-parse HEAD 2>$null
        if ($LASTEXITCODE -eq 0 -and $commit) {
            $source = "$commit".Trim()
            $status = & git -C $src status --porcelain -- $skills 'PRINCIPLES.md' 2>$null
            $dirty = [bool]$status
        }
    } catch {
        $source = 'unknown'
    } finally {
        $ErrorActionPreference = $previous
    }
}
$manifest = [ordered]@{
    source       = $source
    source_dirty = $dirty
    installed_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    files        = $installed
}
$manifestPath = Join-Path $Target 'acs-install.json'
[System.IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 3), [System.Text.UTF8Encoding]::new($false))
Write-Host "  recorded: acs-install.json"

Write-Host ""
Write-Host "Installed Agent Cognition Skills to: $Target"
Write-Host "Action: Run (/improve)"
Write-Host "Automatic: intent before work; record afterward; goal and learning when evidence requires them"
if ($Research) {
    Write-Host "Research: /probe installed for ARF experiments"
} else {
    Write-Host "Probe omitted. Re-run with -Research only for ARF experiments"
}
