$ErrorActionPreference = 'Stop'

Set-Location $PSScriptRoot

$projectName = Split-Path $PSScriptRoot -Leaf
$distDir = Join-Path $PSScriptRoot 'dist'
$stagingRoot = Join-Path $distDir 'staging'
$stagingDir = Join-Path $stagingRoot $projectName
$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$zipPath = Join-Path $distDir ("$projectName-$timestamp.zip")

$excludePatterns = @(
  '.venv',
  '.env',
  'dist',
  '.git',
  '__pycache__',
  '*.pyc',
  '*.pyo',
  '*.pyd',
  '*.log'
)

function Should-Exclude($relativePath, $name) {
  foreach ($pattern in $excludePatterns) {
    if ($name -eq $pattern) { return $true }
    if ($relativePath -like "$pattern") { return $true }
    if ($relativePath -like "$pattern\*") { return $true }
    if ($name -like $pattern) { return $true }
  }
  return $false
}

if (Test-Path $stagingRoot) {
  Remove-Item -Recurse -Force $stagingRoot
}
New-Item -ItemType Directory -Force $stagingDir | Out-Null
New-Item -ItemType Directory -Force $distDir | Out-Null

Get-ChildItem -Force $PSScriptRoot | ForEach-Object {
  $name = $_.Name
  if ($name -in @('.', '..')) { return }
  if (Should-Exclude $name $name) { return }

  $destination = Join-Path $stagingDir $name
  if ($_.PSIsContainer) {
    Copy-Item -Recurse -Force $_.FullName $destination
  } else {
    Copy-Item -Force $_.FullName $destination
  }
}

Get-ChildItem -Recurse -Force $stagingDir | ForEach-Object {
  $relativePath = $_.FullName.Substring($stagingDir.Length).TrimStart('\')
  if (-not $relativePath) { return }
  if (Should-Exclude $relativePath $_.Name) {
    if ($_.PSIsContainer) {
      Remove-Item -Recurse -Force $_.FullName
    } else {
      Remove-Item -Force $_.FullName
    }
  }
}

if (Test-Path $zipPath) {
  Remove-Item -Force $zipPath
}

Compress-Archive -Path (Join-Path $stagingRoot '*') -DestinationPath $zipPath -Force

Write-Host "Package created: $zipPath"
Write-Host 'Excluded:'
$excludePatterns | ForEach-Object { Write-Host " - $_" }
