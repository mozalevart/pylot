param([switch]$SkipInstall, [int]$Port = 8000)
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
$worker = $null
try {
    $venvDir = '.venv'
    if (Test-Path -LiteralPath '.venv/Scripts/python.exe') {
        cmd.exe /d /c '.venv\Scripts\python.exe -c "import sys; sys.exit(sys.version_info[:2] != (3, 13))" >nul 2>&1'
        if ($LASTEXITCODE) { $venvDir = '.venv-local' }
    }
    $venvPython = Join-Path $venvDir 'Scripts/python.exe'
    $valid = $false
    if (Test-Path -LiteralPath $venvPython) {
        & $venvPython -c "import sys; sys.exit(sys.version_info[:2] != (3, 13))" 2>$null
        $valid = $LASTEXITCODE -eq 0
    }
    if (!$valid) {
        $created = $false
        if (Get-Command py -ErrorAction SilentlyContinue) {
            py -3.13 -m venv $venvDir
            $created = $LASTEXITCODE -eq 0
        }
        if (!$created -and (Get-Command python -ErrorAction SilentlyContinue)) {
            python -c "import sys; sys.exit(sys.version_info[:2] != (3, 13))"
            if ($LASTEXITCODE -eq 0) {
                python -m venv $venvDir
                $created = $LASTEXITCODE -eq 0
            }
        }
        if (!$created) { throw 'Install Python 3.13 on this computer and run the script again.' }
    }
    $polyotPython = (Resolve-Path -LiteralPath $venvPython).Path
    function Invoke-PolyotPython {
        & $polyotPython @args
        if ($LASTEXITCODE) { throw "Python failed with exit code $LASTEXITCODE." }
    }
    if ($SkipInstall) {
        & $polyotPython -c 'import django, psycopg, tzdata'
        if ($LASTEXITCODE) { $SkipInstall = $false }
    }
    if (!$SkipInstall) { Invoke-PolyotPython -m pip install -r requirements.txt }
    Invoke-PolyotPython -X utf8 manage.py migrate --noinput
    Invoke-PolyotPython -X utf8 manage.py seed_demo
    Invoke-PolyotPython -X utf8 manage.py create_initial_admin
    $worker = Start-Process -FilePath $polyotPython -ArgumentList '-X','utf8','manage.py','expire_orders','--watch' -PassThru -WindowStyle Hidden
    Write-Host "Polyot: http://127.0.0.1:$Port/"
    Invoke-PolyotPython -X utf8 manage.py runserver "127.0.0.1:$Port" --noreload
} finally {
    if ($worker -and !$worker.HasExited) { Stop-Process -Id $worker.Id }
    Pop-Location
}

