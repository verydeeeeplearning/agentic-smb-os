[CmdletBinding()]
param([ValidateSet('start', 'stop', 'status')][string] $Mode = 'status')
$ErrorActionPreference = 'Stop'
$StudioRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$StudioPython = (Join-Path $StudioRoot '.venv-smb-agent/Scripts/python.exe').Replace('/', '\')
$StudioBasePython = (& $StudioPython -c 'import sys; print(sys._base_executable)').Trim()
if ($LASTEXITCODE -ne 0) { throw 'The Studio worker environment could not be verified.' }
$StudioScript = (Join-Path $PSScriptRoot 'studio_worker.py').Replace('/', '\')
$StudioDirectory = Join-Path $StudioRoot '.local/smb-os/studio'
$StudioStatePath = Join-Path $StudioDirectory 'service.json'
New-Item -ItemType Directory -Path $StudioDirectory -Force | Out-Null
$StudioState = if (Test-Path -LiteralPath $StudioStatePath) { Get-Content -LiteralPath $StudioStatePath -Raw | ConvertFrom-Json } else { $null }
$StudioProcess = if ($StudioState) { Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$StudioState.pid)" } else { $null }
$StudioOwned = $StudioProcess -and $StudioProcess.ExecutablePath -in @($StudioPython, $StudioBasePython) -and $StudioProcess.CommandLine.Contains($StudioScript)
if ($Mode -eq 'stop' -and $StudioOwned) {
    Stop-Process -Id $StudioProcess.ProcessId
    $StudioOwned = $false
}
if ($Mode -eq 'start' -and -not $StudioOwned) {
    if (-not (Test-Path -LiteralPath (Join-Path $StudioDirectory 'worker-config.json'))) { throw 'Prepare the isolated Studio fixture first.' }
    $StudioStarted = Start-Process -FilePath $StudioPython -ArgumentList @("`"$StudioScript`"") -WorkingDirectory $StudioRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $StudioDirectory 'launch.stdout.log') -RedirectStandardError (Join-Path $StudioDirectory 'launch.stderr.log')
    @{status = 'starting'; pid = $StudioStarted.Id} | ConvertTo-Json
} else {
    @{status = $(if ($StudioOwned) {'running'} else {'stopped'}); pid = $(if ($StudioOwned) {$StudioProcess.ProcessId} else {$null})} | ConvertTo-Json
}
