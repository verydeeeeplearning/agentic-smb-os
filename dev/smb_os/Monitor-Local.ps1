[CmdletBinding()]
param(
    [ValidateSet('start', 'stop', 'status')]
    [string] $Mode = 'status',
    [Parameter(Mandatory = $true)]
    [Guid] $Monitor
)
$ErrorActionPreference = 'Stop'
$MonitorRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$MonitorPython = (Join-Path $MonitorRoot '.venv-smb-agent/Scripts/python.exe').Replace('/', '\')
$MonitorBasePython = (& $MonitorPython -c 'import sys; print(sys._base_executable)').Trim()
if ($LASTEXITCODE -ne 0) { throw 'The inventory worker environment could not be verified.' }
$MonitorScript = (Join-Path $PSScriptRoot 'monitor_worker.py').Replace('/', '\')
$MonitorDirectory = Join-Path $MonitorRoot '.local/smb-os/monitor'
$MonitorRef = $Monitor.ToString()
$MonitorStatePath = Join-Path $MonitorDirectory "service-$MonitorRef.json"
New-Item -ItemType Directory -Path $MonitorDirectory -Force | Out-Null
$MonitorState = if (Test-Path -LiteralPath $MonitorStatePath) { Get-Content -LiteralPath $MonitorStatePath -Raw | ConvertFrom-Json } else { $null }
$MonitorProcess = if ($MonitorState) { Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$MonitorState.pid)" } else { $null }
$MonitorOwned = $MonitorProcess -and $MonitorProcess.ExecutablePath -in @($MonitorPython, $MonitorBasePython) -and $MonitorProcess.CommandLine.Contains($MonitorScript) -and $MonitorProcess.CommandLine.Contains("--monitor $MonitorRef")
if ($Mode -eq 'stop' -and $MonitorOwned) {
    Stop-Process -Id $MonitorProcess.ProcessId
    $MonitorOwned = $false
}
if ($Mode -eq 'start' -and -not $MonitorOwned) {
    $MonitorArguments = @("`"$MonitorScript`"", '--monitor', $MonitorRef)
    $MonitorStarted = Start-Process -FilePath $MonitorPython -ArgumentList $MonitorArguments -WorkingDirectory $MonitorRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $MonitorDirectory "launch-$MonitorRef.stdout.log") -RedirectStandardError (Join-Path $MonitorDirectory "launch-$MonitorRef.stderr.log")
    @{status = 'starting'; pid = $MonitorStarted.Id; monitor_ref = $MonitorRef} | ConvertTo-Json
} else {
    @{status = $(if ($MonitorOwned) {'running'} else {'stopped'}); pid = $(if ($MonitorOwned) {$MonitorProcess.ProcessId} else {$null}); monitor_ref = $MonitorRef} | ConvertTo-Json
}
