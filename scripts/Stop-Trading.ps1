$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Python = Join-Path $Root ".venv\Scripts\python.exe"
& $Python (Join-Path $Root "scripts\trading_launcher.py") --stop
exit $LASTEXITCODE
