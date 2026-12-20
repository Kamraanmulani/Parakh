# Runs the database, backend and frontend on this machine, then open http://localhost:3000.
#   .\run-local.ps1          offline stand-in speech: no paid calls, the AI voice is a tone
#   .\run-local.ps1 -Live    real Gnani and OpenAI calls with the keys in backend\.env (paid)
param([switch]$Live, [string]$DataDir = "$PSScriptRoot\.local")
$ErrorActionPreference = 'Stop'

$env:Path = ($env:Path -replace '"', '') + ";$env:SystemRoot\System32"
$env:APP_ENV = 'local'
$env:PROVIDER_MODE = if ($Live) { 'live' } else { 'fixture' }
$env:MONGODB_URI = 'mongodb://127.0.0.1:27018/?replicaSet=rs0&directConnection=true'
$env:MONGODB_DB = 'gnani_interviewer_dev'
$env:PUBLIC_ORIGIN = 'http://localhost:3000'

function Test-Port($port) { [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) }
foreach ($port in 8000, 3000) {
    if (Test-Port $port) { throw "Port $port is in use. Close the earlier backend or frontend window first." }
}

# The app needs a replica set. This is a separate one, so the Windows MongoDB service is untouched.
if (-not (Test-Port 27018)) {
    $mongod = Get-ChildItem 'C:\Program Files\MongoDB\Server\*\bin\mongod.exe' | Select-Object -Last 1
    if (-not $mongod) { throw 'MongoDB Server is not installed.' }
    New-Item -ItemType Directory -Force "$DataDir\rs0" | Out-Null
    Start-Process $mongod.FullName -WindowStyle Minimized -ArgumentList "--replSet rs0 --port 27018 --bind_ip 127.0.0.1 --dbpath `"$DataDir\rs0`""
}

Set-Location "$PSScriptRoot\backend"
uv run python -c "from pymongo import MongoClient as M
a = M('mongodb://127.0.0.1:27018/?directConnection=true', serverSelectionTimeoutMS=30000).admin
try: a.command('replSetInitiate', {'_id': 'rs0', 'members': [{'_id': 0, 'host': '127.0.0.1:27018'}]})
except Exception as e:
    if 'already initialized' not in str(e): raise"
if ($LASTEXITCODE -ne 0) { throw 'The database did not start.' }

# The first run creates the reviewer you sign in as. The password is not saved anywhere by this script.
$marker = "$DataDir\reviewer-created"
if (-not (Test-Path $marker)) {
    while (-not $env:BOOTSTRAP_REVIEWER_LOGIN) { $env:BOOTSTRAP_REVIEWER_LOGIN = Read-Host 'Choose a reviewer login (for example you@example.test)' }
    while (-not $env:BOOTSTRAP_REVIEWER_PASSWORD) {
        $secure = Read-Host 'Choose a reviewer password' -AsSecureString
        $env:BOOTSTRAP_REVIEWER_PASSWORD = [Net.NetworkCredential]::new('', $secure).Password
    }
}
uv run python -m app.db.bootstrap
if ($LASTEXITCODE -ne 0) { throw 'Database setup failed (see the message above).' }
if ($env:BOOTSTRAP_REVIEWER_PASSWORD) { New-Item -ItemType File -Force $marker | Out-Null }
Remove-Item Env:BOOTSTRAP_REVIEWER_LOGIN, Env:BOOTSTRAP_REVIEWER_PASSWORD -ErrorAction SilentlyContinue

# Backend in its own window; close that window to stop it.
Start-Process powershell -ArgumentList '-NoExit', '-Command', 'uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload' -WorkingDirectory "$PSScriptRoot\backend"
# The worker ends interviews whose time ran out with nobody connected, and deletes expired data.
Start-Process powershell -ArgumentList '-NoExit', '-Command', 'uv run python -m app.worker' -WorkingDirectory "$PSScriptRoot\backend"

Set-Location "$PSScriptRoot\frontend"
if (-not (Test-Path node_modules)) { npm ci }
Write-Host "`nOpen http://localhost:3000  (Ctrl+C here stops the frontend)`n" -ForegroundColor Green
npm run dev
