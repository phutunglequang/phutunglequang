$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$app = Join-Path $projectRoot "app.py"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Python virtual environment not found. Create .venv and install requirements.txt first."
}

& $python -m streamlit run $app `
    --server.address 127.0.0.1 `
    --server.port 8501 `
    --server.headless true

if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
