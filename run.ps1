# Start the datalogger report app and open it in the browser.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$probe = "import fastapi, uvicorn, pandas, openpyxl, xlrd, pyarrow, multipart"

# Prefer an existing .venv, then the system Python if it already has everything,
# and only build a virtual environment as a last resort.
$python = $null
if (Test-Path ".venv\Scripts\python.exe") {
    $python = ".venv\Scripts\python.exe"
} else {
    & python -c $probe 2>$null
    if ($LASTEXITCODE -eq 0) {
        $python = "python"
        Write-Host "Using the system Python (dependencies already present)." -ForegroundColor DarkGray
    }
}

if (-not $python) {
    Write-Host "Creating virtual environment (one time, ~1 min)..." -ForegroundColor Cyan
    python -m venv .venv
    & ".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
    & ".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt
    $python = ".venv\Scripts\python.exe"
}

Write-Host "Serving on http://127.0.0.1:8765  (Ctrl+C to stop)" -ForegroundColor Green
Start-Process "http://127.0.0.1:8765"
& $python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
