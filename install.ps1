$ErrorActionPreference = 'Stop'

Set-Location $PSScriptRoot

function Get-SystemPython {
  if (Get-Command py -ErrorAction SilentlyContinue) {
    return @('py', '-3')
  }
  if (Get-Command python -ErrorAction SilentlyContinue) {
    return @('python')
  }
  throw 'Python 3 not found. Please install Python 3.11+ and ensure py or python is in PATH.'
}

$systemPython = Get-SystemPython
$venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$needsRecreate = $true

if (Test-Path $venvPython) {
  try {
    & $venvPython -c "import sys; print(sys.executable)" | Out-Null
    $needsRecreate = $false
  } catch {
    Write-Host 'Detected broken or copied .venv from another machine. Recreating virtual environment...'
    $needsRecreate = $true
  }
}

if ($needsRecreate -and (Test-Path '.venv')) {
  Remove-Item -Recurse -Force '.venv'
}

if ($needsRecreate) {
  Write-Host 'Creating virtual environment...'
  & $systemPython[0] $systemPython[1..($systemPython.Length-1)] -m venv .venv
}

if (-not (Test-Path $venvPython)) {
  throw 'Python virtual environment was not created successfully.'
}

Write-Host 'Upgrading pip...'
& $venvPython -m pip install --upgrade pip

Write-Host 'Installing proxy requirements...'
& $venvPython -m pip install -r requirements.txt

Write-Host 'Installing vendored perplexity-ai...'
& $venvPython -m pip install -e .\vendor\perplexity-ai

if (-not (Test-Path '.env')) {
  Copy-Item '.env.example' '.env'
  Write-Host 'Created .env from .env.example'
}

Write-Host ''
Write-Host 'Install complete.'
Write-Host 'Next steps:'
Write-Host '1. Edit .env and fill PROXY_PERPLEXITY_COOKIES'
Write-Host '2. Run .\run.ps1'
