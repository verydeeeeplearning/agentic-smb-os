[CmdletBinding()]
param(
    [ValidatePattern('\A(?-i:agentic_smb(?:_[a-z0-9_]+)?(?:,agentic_smb(?:_[a-z0-9_]+)?)*)\z')]
    [string] $Modules = 'agentic_smb'
)
$ErrorActionPreference = 'Stop'
$I5Root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$I5Directory = Join-Path $I5Root '.local/smb-os/i5'
$I5Compose = Join-Path $PSScriptRoot 'docker/compose.yaml'
New-Item -ItemType Directory -Path (Join-Path $I5Directory 'docker-output') -Force | Out-Null
$I5Label = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ') + '-' + [Guid]::NewGuid().ToString('N').Substring(0, 8)
Push-Location -LiteralPath $I5Root
try {
    & docker compose -f $I5Compose build test
    if ($LASTEXITCODE -ne 0) { throw 'The isolated Linux image build failed.' }
    $I5Output = @(& docker compose -f $I5Compose run --rm --env "SMB_TEST_MODULES=$Modules" test 2>&1 | Tee-Object -FilePath (Join-Path $I5Directory ($I5Label + '.docker.log')))
    $I5ExitCode = $LASTEXITCODE
    $I5JsonLine = $I5Output | Where-Object { $_.ToString().Trim().StartsWith('{') } | Select-Object -Last 1
    if (-not $I5JsonLine) { throw 'Docker returned no fresh test summary.' }
    $I5Result = $I5JsonLine.ToString() | ConvertFrom-Json
    if ($I5ExitCode -ne 0 -or -not $I5Result.passed -or $I5Result.tests -le 0 -or $I5Result.failed -ne 0 -or $I5Result.errors -ne 0) {
        throw 'The isolated Linux addon test gate failed.'
    }
    $I5Result | ConvertTo-Json -Depth 8
} finally {
    Pop-Location
}
