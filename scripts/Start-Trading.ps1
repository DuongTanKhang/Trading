$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Python = Join-Path $Root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $Python)) { throw "Install the project virtual environment first" }
Start-Process -FilePath $Python -ArgumentList ('"' + (Join-Path $Root "scripts\trading_launcher.py") + '"')
