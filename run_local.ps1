# Start ProteinScope locally on its own port so it never clashes with other
# Streamlit apps (they use 8501 by default). Opens http://localhost:8517
# Usage, from this folder:   .\run_local.ps1
# Optional other port:       .\run_local.ps1 -Port 8600
param([int]$Port = 8517)

Set-Location -Path $PSScriptRoot
if (Test-Path ".\.venv\Scripts\Activate.ps1") { . ".\.venv\Scripts\Activate.ps1" }
python -m streamlit run app.py --server.port $Port --server.address localhost
