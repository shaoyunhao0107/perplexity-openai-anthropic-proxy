$envFile = Join-Path $PSScriptRoot '.env'
if (Test-Path $envFile) {
  Get-Content $envFile | ForEach-Object {
    if ($_ -match '^\s*#' -or $_ -match '^\s*$') { return }
    $name, $value = $_ -split '=', 2
    if ($name -and $value) {
      [System.Environment]::SetEnvironmentVariable($name.Trim(), $value.Trim())
    }
  }
}

if (-not $env:PROXY_HOST) { $env:PROXY_HOST = '127.0.0.1' }
if (-not $env:PROXY_PORT) { $env:PROXY_PORT = '8787' }
if (-not $env:PYTHONUTF8) { $env:PYTHONUTF8 = '1' }

if (-not $env:HTTP_PROXY -and $env:PROXY_HTTP_PROXY) {
  $env:HTTP_PROXY = $env:PROXY_HTTP_PROXY
}
if (-not $env:HTTPS_PROXY -and $env:PROXY_HTTPS_PROXY) {
  $env:HTTPS_PROXY = $env:PROXY_HTTPS_PROXY
}
if (-not $env:HTTP_PROXY -and -not $env:HTTPS_PROXY) {
  $env:HTTP_PROXY = 'http://127.0.0.1:7897'
  $env:HTTPS_PROXY = 'http://127.0.0.1:7897'
}

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
  throw "python not found at $python. Please run: .\install.ps1"
}

try {
  & $python -c "import sys; print(sys.executable)" | Out-Null
} catch {
  throw 'The local .venv is broken or was copied from another machine. Please run .\install.ps1 to recreate it.'
}

$reload = $false
if ($env:PROXY_RELOAD -and $env:PROXY_RELOAD.ToLower() -in @('1','true','yes','on')) {
  $reload = $true
}

Write-Host "Starting proxy on http://${env:PROXY_HOST}:${env:PROXY_PORT}"
Write-Host "HTTP_PROXY=$($env:HTTP_PROXY)"
Write-Host "HTTPS_PROXY=$($env:HTTPS_PROXY)"
Write-Host "PYTHONUTF8=$($env:PYTHONUTF8)"
Write-Host "RELOAD=$reload"

if ($reload) {
  & $python -m uvicorn app.main:app --host ${env:PROXY_HOST} --port ${env:PROXY_PORT} --reload
} else {
  & $python -m uvicorn app.main:app --host ${env:PROXY_HOST} --port ${env:PROXY_PORT}
}
