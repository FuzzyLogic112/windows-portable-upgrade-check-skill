<#
.SYNOPSIS
    Install the windows-portable-upgrade-check Agent Skill into your local skills directory.

.DESCRIPTION
    Copies skills/windows-portable-upgrade-check (SKILL.md, scripts/, references/)
    into a standard Agent Skills location:
      - agents      : %USERPROFILE%\.agents\skills\windows-portable-upgrade-check  (default, cross-runtime)
      - claude      : %USERPROFILE%\.claude\skills\windows-portable-upgrade-check  (Claude Code)
      - antigravity : %USERPROFILE%\.gemini\config\skills\windows-portable-upgrade-check
      - custom      : use -Destination <path>

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install-skill.ps1 -Target agents
#>
[CmdletBinding()]
param(
    [ValidateSet("agents", "claude", "antigravity", "custom")]
    [string]$Target = "agents",

    [string]$Destination = "",
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$skillName = "windows-portable-upgrade-check"
$sourceDir = Join-Path $repoRoot "skills\$skillName"

if (-not (Test-Path -LiteralPath (Join-Path $sourceDir "SKILL.md"))) {
    throw "Skill source directory not found: $sourceDir"
}

switch ($Target) {
    "agents"      { $destDir = Join-Path $env:USERPROFILE ".agents\skills\$skillName" }
    "claude"      { $destDir = Join-Path $env:USERPROFILE ".claude\skills\$skillName" }
    "antigravity" { $destDir = Join-Path $env:USERPROFILE ".gemini\config\skills\$skillName" }
    "custom"      {
        if (-not $Destination) { throw "When -Target custom is used, -Destination is required." }
        $destDir = $Destination
    }
}

if (Test-Path -LiteralPath $destDir) {
    if (-not $Force) {
        Write-Host "Destination already exists: $destDir" -ForegroundColor Yellow
        Write-Host "Re-run with -Force to overwrite." -ForegroundColor Yellow
        exit 1
    }
    Remove-Item -LiteralPath $destDir -Recurse -Force
}

$parentDir = Split-Path -Parent $destDir
New-Item -ItemType Directory -Force -Path $parentDir | Out-Null
Copy-Item -LiteralPath $sourceDir -Destination $destDir -Recurse -Force

Write-Host "Installed '$skillName' to: $destDir" -ForegroundColor Green
Write-Host "Files:" -ForegroundColor Cyan
Get-ChildItem -LiteralPath $destDir -Recurse -File | ForEach-Object {
    Write-Host "  - $($_.FullName.Substring($destDir.Length + 1))"
}
