<#
.SYNOPSIS
    Windows PowerShell 5.1+ wrapper for the windows-portable-upgrade-check verification engine.

.DESCRIPTION
    Safely invokes verify_portable_upgrade.py with UTF-8 encoding and proper handling
    of paths containing Chinese characters and spaces. Never touches existing installed
    software or real user profile data.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\Invoke-PortableUpgradeCheck.ps1 `
        -Profile .\profile.json -WorkDir "$env:TEMP\便携软件升级验收 中文 空格" -Report .\report.md
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Profile,

    [string]$OldZip,
    [string]$NewZip,
    [string]$OldSha256,
    [string]$NewSha256,
    [string]$ChecksumFile,
    [string]$WorkDir,
    [string]$Report,
    [string]$JsonOut,
    [switch]$RequireChecksum,
    [switch]$SanitizePaths,
    [string]$PythonExe = "python"
)

$ErrorActionPreference = "Stop"

# Enforce UTF-8 output encoding for Windows PowerShell 5.1 with Chinese paths
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $utf8NoBom
$OutputEncoding = $utf8NoBom
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$pyScript = Join-Path $scriptDir "verify_portable_upgrade.py"

if (-not (Test-Path -LiteralPath $pyScript)) {
    throw "Verification engine not found: $pyScript"
}

$pyCmd = Get-Command $PythonExe -ErrorAction SilentlyContinue
if (-not $pyCmd) {
    $pyLauncher = Get-Command "py" -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        $PythonExe = "py"
        $argsList = @("-3", $pyScript, "run", "--profile", $Profile)
    } else {
        throw "Python 3.9+ was not found in PATH. Install Python or pass -PythonExe <path>."
    }
} else {
    $argsList = @($pyScript, "run", "--profile", $Profile)
}

if ($PSBoundParameters.ContainsKey("OldZip"))       { $argsList += @("--old-zip", $OldZip) }
if ($PSBoundParameters.ContainsKey("NewZip"))       { $argsList += @("--new-zip", $NewZip) }
if ($PSBoundParameters.ContainsKey("OldSha256"))    { $argsList += @("--old-sha256", $OldSha256) }
if ($PSBoundParameters.ContainsKey("NewSha256"))    { $argsList += @("--new-sha256", $NewSha256) }
if ($PSBoundParameters.ContainsKey("ChecksumFile")) { $argsList += @("--checksum-file", $ChecksumFile) }
if ($PSBoundParameters.ContainsKey("WorkDir"))      { $argsList += @("--work-dir", $WorkDir) }
if ($PSBoundParameters.ContainsKey("Report"))       { $argsList += @("--report", $Report) }
if ($PSBoundParameters.ContainsKey("JsonOut"))      { $argsList += @("--json-out", $JsonOut) }
if ($RequireChecksum)                               { $argsList += "--require-checksum" }
if ($SanitizePaths)                                 { $argsList += "--sanitize-paths" }

$prevErrPref = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    & $PythonExe @argsList
    $exitCode = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $prevErrPref
}

exit $exitCode
