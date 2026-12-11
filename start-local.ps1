param([int]$Port = 8000, [int]$DatabasePort = 55440)
$ErrorActionPreference = 'Stop'
$bin = Join-Path $PSScriptRoot 'pgsql/bin'
if (!(Test-Path -LiteralPath (Join-Path $bin 'pg_ctl.exe'))) {
    $bin = Join-Path $PSScriptRoot '../tmp/pgsql/bin'
}
$local = Join-Path $PSScriptRoot '.local-db'
$data = Join-Path $local 'data'
$passwordFile = Join-Path $local 'password'

function Invoke-Pg([string]$Program) {
    & (Join-Path $bin "$Program.exe") @args
    if ($LASTEXITCODE) { throw "$Program failed with exit code $LASTEXITCODE." }
}

if (!(Test-Path -LiteralPath (Join-Path $bin 'pg_ctl.exe'))) {
    throw 'Portable PostgreSQL is missing. Extract the complete PolyotSolution-Windows archive or see README.md.'
}
New-Item -ItemType Directory -Force $local | Out-Null
if (!(Test-Path -LiteralPath $passwordFile)) {
    [guid]::NewGuid().ToString('N') | Set-Content -Encoding ascii -LiteralPath $passwordFile
}
if (!(Test-Path -LiteralPath (Join-Path $data 'PG_VERSION'))) {
    Invoke-Pg initdb -D $data -U polyot --auth=scram-sha-256 "--pwfile=$passwordFile" --encoding=UTF8 --locale=C
}
$env:DB_NAME = 'postgres'
$env:DB_USER = 'polyot'
$env:DB_PASSWORD = Get-Content -LiteralPath $passwordFile
$env:DB_HOST = '127.0.0.1'
$env:DB_PORT = "$DatabasePort"
Remove-Item Env:POLYOT_SQLITE_SMOKE -ErrorAction SilentlyContinue
Invoke-Pg pg_ctl -D $data -l (Join-Path $local 'postgres.log') -o "-h 127.0.0.1 -p $DatabasePort" -w start
try {
    & (Join-Path $PSScriptRoot 'start.ps1') -SkipInstall:(Test-Path (Join-Path $PSScriptRoot '.venv/Scripts/python.exe')) -Port $Port
} finally {
    Invoke-Pg pg_ctl -D $data -m fast -w stop
}
