# Run project commands from Windows even if a copied venv lost its base interpreter.
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = "$PSScriptRoot;$env:PYTHONPATH"
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$base = Get-Content -LiteralPath (Join-Path $PSScriptRoot '.venv\pyvenv.cfg') |
    Where-Object { $_ -like 'executable = *' } | Select-Object -First 1
$working = $false
if ($base -and (Test-Path -LiteralPath $python)) {
    try {
        & $python -V *> $null
        $working = ($LASTEXITCODE -eq 0)
    } catch { $working = $false }
}
if (-not $working) {
    $python = Join-Path $HOME '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        throw 'Please recreate .venv with Python 3.12 and install the project dependencies.'
    }
    $env:PYTHONPATH = "$PSScriptRoot\.venv\Lib\site-packages;$env:PYTHONPATH"
}
Push-Location -LiteralPath $PSScriptRoot
try {
    & $python @args
    $result = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $result
