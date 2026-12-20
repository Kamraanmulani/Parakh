# Creates the collections, preset roles and your reviewer sign-in in the hosted database.
# Run once from the repository root:  .\infra\bootstrap-atlas.ps1
# The connection string and password are typed here, kept in this process only and never saved.
$ErrorActionPreference = 'Stop'
$names = 'APP_ENV', 'PROVIDER_MODE', 'MONGODB_URI', 'MONGODB_DB', 'MONGODB_TIMEOUT_MS',
         'BOOTSTRAP_REVIEWER_LOGIN', 'BOOTSTRAP_REVIEWER_PASSWORD'

function Read-Secret($prompt) {
    [Net.NetworkCredential]::new('', (Read-Host $prompt -AsSecureString)).Password
}

$before = @{}
foreach ($name in $names) { $before[$name] = [Environment]::GetEnvironmentVariable($name) }
try {
    $env:APP_ENV = 'local'
    $env:PROVIDER_MODE = 'fixture'   # no speech or model calls are made by this step
    $env:MONGODB_DB = 'gnani_interviewer'
    $env:MONGODB_TIMEOUT_MS = '15000'
    $env:MONGODB_URI = Read-Secret 'Atlas connection string (mongodb+srv://..., hidden)'
    $env:BOOTSTRAP_REVIEWER_LOGIN = Read-Host 'Choose a reviewer login (for example you@example.test)'
    $first = Read-Secret 'Choose a reviewer password (hidden, 12 characters or more)'
    if ($first.Length -lt 12) { throw 'Use at least 12 characters.' }
    if ($first -cne (Read-Secret 'Type it again')) { throw 'The passwords differ.' }
    $env:BOOTSTRAP_REVIEWER_PASSWORD = $first

    Push-Location "$PSScriptRoot\..\backend"
    try {
        uv run python -m app.db.bootstrap
        if ($LASTEXITCODE -ne 0) { throw 'Setup failed. Check the string, the user and Atlas Network Access.' }
    } finally { Pop-Location }
}
finally {
    foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, $before[$name]) }
    $first = $null
}
