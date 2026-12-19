$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Relay environment missing' }
$logdir = Join-Path $env:LOCALAPPDATA 'BiliSessionRelay\logs'
New-Item -ItemType Directory -Path $logdir -Force | Out-Null
$log = Join-Path $logdir 'maintain.log'
$err = Join-Path $logdir 'maintain-error.log'
if ((Test-Path -LiteralPath $log) -and (Get-Item -LiteralPath $log).Length -gt 1048576) { Move-Item -LiteralPath $log -Destination ($log + '.old') -Force }
$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
Add-Content -LiteralPath $log -Value "[$stamp] start" -Encoding utf8
$env:PYTHONPATH = $repo
Push-Location -LiteralPath $repo
try { & $python -m relay.cli maintain 1>> $log 2>> $err; $code = $LASTEXITCODE } finally { Pop-Location }
Add-Content -LiteralPath $log -Value "[$stamp] exit=$code" -Encoding utf8
exit $code