$ErrorActionPreference = "Stop"

# Use script root if running as a file, otherwise use current directory
$basePath = if ($PSScriptRoot) { $PSScriptRoot } else { Get-Location }
$venvPath = Join-Path $basePath "venv"
$activateScript = Join-Path $venvPath "Scripts\Activate.ps1"

Write-Host "--- AuditInterface Environment Setup ---" -ForegroundColor Cyan

# 1. Idempotent .env creation
$envFile = Join-Path $basePath ".env"
if (-not (Test-Path $envFile)) {
    Write-Host "[+] Generating .env template..." -ForegroundColor Gray
    $envTemplate = @"
# CyberArk Configuration
CYBERARK_TENANT_ID=
CYBERARK_CLIENT_ID=
CYBERARK_CLIENT_SECRET=
CYBERARK_APP_NAME=
CYBERARK_AUDIT_URL=
CYBERARK_API_KEY=

# SentinelOne Configuration
S1_BASE_URL=
S1_API_KEY=
S1_ACCOUNT_ID=
"@
    Set-Content -Path $envFile -Value $envTemplate
    Write-Host "[!] Action Required: Populate the .env file with your credentials." -ForegroundColor Yellow
}

# 2. Idempotent VENV creation
if (-not (Test-Path $venvPath)) {
    Write-Host "[+] Creating virtual environment..." -ForegroundColor Gray
    python -m venv venv
}

# 3. Idempotent dependency sync
Write-Host "[+] Syncing dependencies..." -ForegroundColor Gray
$pythonExe = Join-Path $venvPath "Scripts\python.exe"
& $pythonExe -m pip install --upgrade pip --quiet
& $pythonExe -m pip install -r requirements.txt --quiet

# 4. Environment Activation (Persistent)
if ($env:VIRTUAL_ENV -ne $venvPath) {
    if (Test-Path $activateScript) {
        Write-Host "[+] Activating virtual environment..." -ForegroundColor Magenta
        . $activateScript
    }
} else {
    Write-Host "[√] Virtual environment is already active." -ForegroundColor Green
}

Write-Host "--- Setup Complete ---" -ForegroundColor Cyan