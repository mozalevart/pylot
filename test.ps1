param([int]$Seconds = 300, [int]$Port = 8000, [int]$DatabasePort = 55440)
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
foreach ($service in @(@{Name='PostgreSQL'; Port=$DatabasePort}, @{Name='Django'; Port=$Port})) {
    if (!(Test-NetConnection -ComputerName 127.0.0.1 -Port $service.Port -InformationLevel Quiet -WarningAction SilentlyContinue)) {
        throw "$($service.Name) is not reachable on 127.0.0.1:$($service.Port). Run start-local.ps1 in another window, finish setup, and check the ports."
    }
}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:DB_NAME = 'postgres'
$env:DB_USER = 'polyot'
$env:DB_PASSWORD = Get-Content -LiteralPath '.local-db\password'
$env:DB_HOST = '127.0.0.1'
$env:DB_PORT = "$DatabasePort"

$python = if (Test-Path '.venv-local\Scripts\python.exe') {
    '.\.venv-local\Scripts\python.exe'
} else {
    '.\.venv\Scripts\python.exe'
}

& $python -X utf8 manage.py load_demo --url "http://127.0.0.1:$Port" --seconds $Seconds |
    Tee-Object -FilePath 'load-result.txt'
exit $LASTEXITCODE
} finally {
    Pop-Location
}
