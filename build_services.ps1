# build_services.ps1
# Requires Run as Administrator
$ErrorActionPreference = "Stop"

# Ensure Admin
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Warning "This script requires Administrator privileges to install services. Please restart PowerShell as Admin."
    exit
}

# Check for NSSM
if (-not (Get-Command "nssm" -ErrorAction SilentlyContinue)) {
    Write-Error "NSSM is not installed or not in your PATH. Please install via 'choco install nssm' or download it from nssm.cc."
    exit
}

$basePath = $PSScriptRoot
$pythonExe = Join-Path $basePath "venv\Scripts\python.exe"
$pullerScript = Join-Path $basePath "puller.py"
$posterScript = Join-Path $basePath "poster.py"

Write-Host "--- Building Windows Services via NSSM ---" -ForegroundColor Cyan

function Install-PythonService {
    param ($ServiceName, $ScriptPath)
    
    # Remove if exists to allow clean reinstalls
    if (Get-Service $ServiceName -ErrorAction SilentlyContinue) {
        Write-Host "Stopping and removing existing service: $ServiceName" -ForegroundColor Yellow
        nssm stop $ServiceName | Out-Null
        nssm remove $ServiceName confirm | Out-Null
    }

    Write-Host "Installing $ServiceName..." -ForegroundColor Gray
    nssm install $ServiceName $pythonExe $ScriptPath | Out-Null
    nssm set $ServiceName AppDirectory $basePath | Out-Null
    
    # Pipe output to log files for debugging
    $logPath = Join-Path $basePath "$ServiceName.log"
    nssm set $ServiceName AppStdout $logPath | Out-Null
    nssm set $ServiceName AppStderr $logPath | Out-Null
    
    Write-Host "[√] $ServiceName configured successfully." -ForegroundColor Green
}

Install-PythonService -ServiceName "AuditInterface_Puller" -ScriptPath $pullerScript
Install-PythonService -ServiceName "AuditInterface_Poster" -ScriptPath $posterScript

Write-Host "`n[!] Services installed but NOT started." -ForegroundColor Cyan
Write-Host "To start the Puller:  Start-Service AuditInterface_Puller"
Write-Host "To start the Poster:  Start-Service AuditInterface_Poster"