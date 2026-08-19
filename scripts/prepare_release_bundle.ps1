param(
    [string]$OutputDir = "release_bundle"
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$target = Join-Path $projectRoot $OutputDir

Write-Host "Creating release bundle at: $target"
New-Item -ItemType Directory -Path $target -Force | Out-Null

$requiredDocs = @(
    "THIRD_PARTY_NOTICES.md",
    "RELEASE_COMPLIANCE_CHECKLIST.md",
    "EULA_TEMPLATE.md",
    "requirements.txt"
)

foreach ($doc in $requiredDocs) {
    $src = Join-Path $projectRoot $doc
    if (-not (Test-Path $src)) {
        throw "Missing required file: $doc"
    }
    Copy-Item $src -Destination (Join-Path $target $doc) -Force
}

$python = Join-Path $projectRoot "venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Python executable not found at $python"
}

$freezePath = Join-Path $target "requirements-lock.txt"
& $python -m pip freeze | Out-File -FilePath $freezePath -Encoding utf8

$licenseReportPath = Join-Path $target "license-summary.txt"
$licenseReport = & $python -m pip show PySide6 PySide6_Essentials PySide6_Addons shiboken6 2>&1
$licenseReport | Out-File -FilePath $licenseReportPath -Encoding utf8

Write-Host "Dependency check: PySide6 stack is expected; verify release environment separately if needed."

Write-Host "Release bundle ready."
Write-Host "Contents:"
Get-ChildItem -Path $target | Select-Object Name, Length
