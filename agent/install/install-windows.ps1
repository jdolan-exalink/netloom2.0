<#
.SYNOPSIS
  Installs the NetLoom agent on Windows (hub-only mode) as a Scheduled Task running as SYSTEM.

.DESCRIPTION
  Requirements: Windows PowerShell 5.1 run as Administrator, WireGuard for Windows
  (https://www.wireguard.com/install/) and Python 3.10+ installed for all users.
  The dashboard (Dispositivos > Alta automática > Windows) gives the exact command, e.g.:

    & ([scriptblock]::Create((irm 'https://vpn.example.com:7772/api/v1/client/agent/install/windows'))) `
        -Url 'https://vpn.example.com:7772' -EnrollKey 'nlek_...' -CertSha256 '<64 hex>'

  What it does:
    - checks WireGuard and Python,
    - creates %ProgramData%\NetLoom readable only by SYSTEM and Administrators,
    - downloads the agent (checking the server certificate fingerprint when given),
    - stores NETLOOM_URL / NETLOOM_CERT_SHA256 / NETLOOM_ENROLL_KEY in agent.env there,
    - registers the "NetLoom Agent" Scheduled Task (at startup, SYSTEM, restarts on failure).
  -Uninstall removes the task, the WireGuard tunnel service and the folder.
#>
param(
  [string]$Url = "",
  [string]$EnrollKey = "",
  [string]$CertSha256 = "",
  [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$TaskName = "NetLoom Agent"
$Dir = Join-Path $env:ProgramData "NetLoom"
$WgDir = Join-Path $env:ProgramFiles "WireGuard"
$WireGuard = Join-Path $WgDir "wireguard.exe"

# throw, not exit: run through [scriptblock]::Create an `exit` would close the admin window.
function Fail([string]$msg) { throw "NetLoom: $msg" }

$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  Fail "run this from PowerShell as Administrator."
}

if ($Uninstall) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  if (Test-Path $WireGuard) { & $WireGuard /uninstalltunnelservice netloom 2>$null }
  Remove-Item -Recurse -Force $Dir -ErrorAction SilentlyContinue
  Write-Host "NetLoom agent removed."
  return
}

# Validate everything before using it: these values end up in files and in a task definition.
if ($Url -notmatch '^https://([A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(:[0-9]{1,5})?$') { Fail "invalid -Url (expected https://host:port)." }
if ($EnrollKey -notmatch '^nlek_[A-Za-z0-9_-]{8,128}$') { Fail "invalid -EnrollKey (expected nlek_...)." }
if ($CertSha256 -and $CertSha256 -notmatch '^[0-9A-Fa-f]{64}$') { Fail "invalid -CertSha256 (expected 64 hex characters)." }
$CertSha256 = $CertSha256.ToLower()

if (-not (Test-Path $WireGuard) -or -not (Test-Path (Join-Path $WgDir "wg.exe"))) {
  Fail "WireGuard for Windows is not installed. Get it from https://www.wireguard.com/install/ (or: winget install WireGuard.WireGuard) and run this again."
}

# Python 3.10+: the py launcher first, then python.exe on PATH. The task needs an absolute path.
$Python = $null
foreach ($cand in @(@("py", "-3"), @("python"))) {
  try {
    $exe = $cand[0]; $rest = @($cand | Select-Object -Skip 1)
    $out = & $exe @rest -c "import sys; print(sys.executable if sys.version_info >= (3, 10) else '')" 2>$null
    if ($LASTEXITCODE -eq 0 -and $out -and (Test-Path $out.Trim())) { $Python = $out.Trim(); break }
  } catch { }
}
if (-not $Python) { Fail "Python 3.10 or newer was not found. Install it for all users from https://www.python.org/downloads/windows/ and run this again." }
if ($Python -like "*\WindowsApps\*") { Fail "found the Microsoft Store Python ($Python); SYSTEM cannot run it. Install Python for all users from python.org." }

# State folder: SYSTEM and Administrators only (it will hold the session and the private key).
New-Item -ItemType Directory -Force -Path $Dir | Out-Null
& icacls $Dir /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" | Out-Null

# Download the agent. With a fingerprint, the certificate must match it exactly (self-signed servers).
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
if ($CertSha256) {
  $pin = $CertSha256
  [Net.ServicePointManager]::ServerCertificateValidationCallback = {
    param($s, $cert, $chain, $errors)
    $h = [Security.Cryptography.SHA256]::Create().ComputeHash($cert.GetRawCertData())
    (-join ($h | ForEach-Object { $_.ToString("x2") })) -eq $pin
  }.GetNewClosure()
}
$Agent = Join-Path $Dir "netloom-agent.py"
Invoke-WebRequest -UseBasicParsing -Uri "$Url/api/v1/client/agent/windows" -OutFile $Agent
if (-not (Select-String -Path $Agent -Pattern "NETLOOM_ENROLL_KEY" -Quiet)) { Fail "the download is not the NetLoom agent." }

$envLines = @("NETLOOM_URL=$Url", "NETLOOM_ENROLL_KEY=$EnrollKey", "NETLOOM_LOG=$Dir\agent.log")
if ($CertSha256) { $envLines += "NETLOOM_CERT_SHA256=$CertSha256" }
Set-Content -Path (Join-Path $Dir "agent.env") -Value $envLines -Encoding ASCII

$action = New-ScheduledTaskAction -Execute $Python -Argument "`"$Agent`"" -WorkingDirectory $Dir
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 `
  -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

Write-Host "NetLoom agent installed. Log: $Dir\agent.log  -  tunnel: WireGuard app, tunnel 'netloom'." -ForegroundColor Green
