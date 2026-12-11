$env:DB_NAME = 'postgres'
$env:DB_USER = 'polyot'
$env:DB_PASSWORD = Get-Content -LiteralPath '.local-db\password'
$env:DB_HOST = '127.0.0.1'
$env:DB_PORT = '55440'

$python = if (Test-Path '.venv-local\Scripts\python.exe') {
    '.\.venv-local\Scripts\python.exe'
} else {
    '.\.venv\Scripts\python.exe'
}

& $python -X utf8 manage.py load_demo --seconds 300 |
    Tee-Object -FilePath 'load-result.txt'