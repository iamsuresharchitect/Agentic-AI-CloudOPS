# Builds the Lambda code bundle (Linux wheels + src/cloudops) into build\lambda. Windows PowerShell 5.1+.
# Usage (from the repository root, with the virtualenv active):  .\scripts\build_lambda.ps1
param([string]$Python = "python")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    if (Test-Path build\lambda) { Remove-Item -Recurse -Force build\lambda }
    New-Item -ItemType Directory -Force build\lambda | Out-Null
    & $Python -m pip install --quiet --target build\lambda --platform manylinux2014_x86_64 --implementation cp `
        --python-version 3.12 --only-binary=:all: "pydantic>=2.6" "httpx>=0.27" "pyyaml>=6"
    if ($LASTEXITCODE -ne 0) { throw "pip install failed (exit $LASTEXITCODE)" }
    Copy-Item -Recurse src\cloudops build\lambda\
    Get-ChildItem build\lambda -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
    $so = Get-ChildItem build\lambda\pydantic_core -Filter *.so -ErrorAction SilentlyContinue
    if (-not $so) { throw "Linux binary for pydantic_core missing - the bundle would not run on Lambda" }
    Write-Host "built build\lambda ($([math]::Round((Get-ChildItem build\lambda -Recurse | Measure-Object Length -Sum).Sum / 1MB, 1)) MB)"
}
finally { Pop-Location }
