param(
    [Parameter(Mandatory=$true)]
    [ValidateSet("api", "web", "wyckoff", "smc", "elliott", "hybrid")]
    [string]$Role
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$Backend = Join-Path $Root "backend"
$env:STUDIO_STATE_DIR = Join-Path $Backend "data\demo"
$env:STUDIO_RUNTIME_MODE = "WINDOWS_MT5_DEMO"
New-Item -ItemType Directory -Force -Path $env:STUDIO_STATE_DIR | Out-Null

if ($Role -eq "web") {
    $env:BACKEND_URL = "http://127.0.0.1:8000"
    Set-Location (Join-Path $Root "frontend")
    & npx.cmd next dev --hostname 127.0.0.1 --port 3100
    exit $LASTEXITCODE
}

if (-not (Test-Path $Python)) {
    throw "Install Python venv and requirements first"
}

if ($Role -eq "api") {
    $EnvFile = Join-Path $Root ".env.windows"
    if (-not (Test-Path $EnvFile)) { throw "Missing local .env.windows" }
    $Line = Get-Content -LiteralPath $EnvFile |
        Where-Object { $_ -match '^DATABASE_URL=' } |
        Select-Object -First 1
    if (-not $Line) { throw "DATABASE_URL missing" }
    $env:DATABASE_URL = $Line.Substring('DATABASE_URL='.Length).Trim()
    if ($env:DATABASE_URL -match 'REPLACE_WITH') {
        throw "Configure the existing PostgreSQL credentials"
    }
    Set-Location $Backend
    & $Python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
    exit $LASTEXITCODE
}

$Config = Join-Path $Root "mt5\demo.config.json"
if (-not (Test-Path $Config)) { throw "Create local MT5 demo config first" }
Set-Location $Backend
& $Python -m app.demo_worker --slot $Role --config $Config
exit $LASTEXITCODE
