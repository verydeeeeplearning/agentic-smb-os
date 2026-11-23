[CmdletBinding()]
param(
    [ValidateSet('prepare', 'test', 'serve')]
    [string] $Mode = 'serve',
    [ValidatePattern('\A(?-i:agentic_smb(?:_[a-z0-9_]+)?(?:,agentic_smb(?:_[a-z0-9_]+)?)*)\z')]
    [string] $Modules = 'agentic_smb',
    [string] $PgBin,
    [int] $PgPort = 54329,
    [int] $HttpPort = 8069
)

$ErrorActionPreference = 'Stop'
$WorkspacePath = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$ModuleNames = $Modules.Split(',')
if ('agentic_smb' -cnotin $ModuleNames -or @($ModuleNames | Select-Object -Unique).Count -ne $ModuleNames.Count) {
    throw 'Select agentic_smb and list each test module once.'
}
foreach ($ModuleName in $ModuleNames) {
    if (-not (Test-Path -LiteralPath (Join-Path $WorkspacePath "custom_addons/$ModuleName/__manifest__.py") -PathType Leaf)) {
        throw "Not a product addon: $ModuleName"
    }
}
$StatePath = Join-Path $WorkspacePath '.local/smb-os'
$DataPath = Join-Path $StatePath 'pgdata'
$SettingsPath = Join-Path $StatePath 'settings.json'
$ConfigPath = Join-Path $StatePath 'odoo.conf'
$PythonPath = Join-Path $WorkspacePath '.venv-smb/Scripts/python.exe'
$PgLogPath = Join-Path $StatePath 'postgres.log'

New-Item -ItemType Directory -Path $StatePath -Force | Out-Null
if (Test-Path -LiteralPath $SettingsPath) {
    $SavedSettings = Get-Content -LiteralPath $SettingsPath -Raw | ConvertFrom-Json
    if (-not $PgBin) { $PgBin = $SavedSettings.pg_bin }
    if (-not $PSBoundParameters.ContainsKey('PgPort')) { $PgPort = $SavedSettings.pg_port }
    if ($PgPort -ne $SavedSettings.pg_port) {
        throw 'The existing isolated cluster uses another port. Keep its saved port.'
    }
}
if (-not $PgBin) { throw 'Pass -PgBin with an existing PostgreSQL 16+ bin directory on the first run.' }
$PgBin = (Resolve-Path -LiteralPath $PgBin).Path
foreach ($BinaryName in @('postgres.exe', 'initdb.exe', 'pg_ctl.exe')) {
    if (-not (Test-Path -LiteralPath (Join-Path $PgBin $BinaryName))) {
        throw "PostgreSQL executable is missing: $BinaryName"
    }
}

Push-Location -LiteralPath $WorkspacePath
try {
    if (-not (Test-Path -LiteralPath $PythonPath)) {
        & uv venv --python 3.12 (Join-Path $WorkspacePath '.venv-smb')
        if ($LASTEXITCODE -ne 0) { throw 'Python environment creation failed.' }
    }
    & uv pip install --python $PythonPath -r (Join-Path $WorkspacePath 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Odoo dependency installation failed.' }
    & uv pip install --python $PythonPath --require-hashes -r (Join-Path $PSScriptRoot 'requirements-addon.lock')
    if ($LASTEXITCODE -ne 0) { throw 'SMB addon dependency installation failed.' }
    & $PythonPath (Join-Path $WorkspacePath 'odoo-bin') --version
    if ($LASTEXITCODE -ne 0) { throw 'Odoo could not import the installed dependencies.' }

    if (-not (Test-Path -LiteralPath (Join-Path $DataPath 'PG_VERSION'))) {
        $PortListener = Get-NetTCPConnection -LocalPort $PgPort -State Listen -ErrorAction SilentlyContinue
        if ($PortListener) { throw 'The requested PostgreSQL port is already in use.' }
        if (Test-Path -LiteralPath $DataPath) {
            if (Get-ChildItem -LiteralPath $DataPath -Force) {
                throw 'The database directory is nonempty and is not an initialized cluster.'
            }
        }
        # This disposable development cluster accepts local connections only.
        & (Join-Path $PgBin 'initdb.exe') -D $DataPath -U smb_os --encoding=UTF8 --locale=C --auth-local=trust --auth-host=trust
        if ($LASTEXITCODE -ne 0) { throw 'Isolated PostgreSQL cluster initialization failed.' }
        @{
            pg_bin = $PgBin
            pg_port = $PgPort
            db_user = 'smb_os'
            databases = @('smb_os_dev', 'smb_os_test')
        } | ConvertTo-Json | Set-Content -LiteralPath $SettingsPath -Encoding UTF8
    }

    & (Join-Path $PgBin 'pg_ctl.exe') -D $DataPath status 2>&1 | Out-Null
    $ClusterRunning = $LASTEXITCODE -eq 0
    if (-not $ClusterRunning) {
        $PortListener = Get-NetTCPConnection -LocalPort $PgPort -State Listen -ErrorAction SilentlyContinue
        if ($PortListener) { throw 'Another process is using the isolated PostgreSQL port.' }
        $StartOptions = "-h 127.0.0.1 -p $PgPort -c max_connections=50"
        $StartArguments = @('-D', "`"$DataPath`"", '-l', "`"$PgLogPath`"", '-o', "`"$StartOptions`"", '-w', 'start')
        $StartResult = Start-Process -FilePath (Join-Path $PgBin 'pg_ctl.exe') -ArgumentList $StartArguments -WindowStyle Hidden -PassThru
        # -Wait also waits for the PostgreSQL server descendant on Windows.
        $StartResult.WaitForExit()
        if ($StartResult.ExitCode -ne 0) { throw "PostgreSQL start failed. See $PgLogPath" }
    }

    & $PythonPath (Join-Path $PSScriptRoot 'prepare_databases.py') --port $PgPort --data-dir $DataPath
    if ($LASTEXITCODE -ne 0) { throw 'Isolated development database verification or creation failed.' }

    if (-not (Test-Path -LiteralPath $ConfigPath)) {
        $MasterPassword = [guid]::NewGuid().ToString('N')
        $OdooDataPath = Join-Path $StatePath 'odoo-data'
        $AddonsPath = @('odoo/addons', 'addons', 'custom_addons') | ForEach-Object { Join-Path $WorkspacePath $_ }
        @"
[options]
addons_path = $($AddonsPath -join ',')
db_host = 127.0.0.1
db_port = $PgPort
db_user = smb_os
db_password =
db_name = smb_os_dev
dbfilter = ^smb_os_dev$
list_db = False
http_interface = 127.0.0.1
http_port = $HttpPort
data_dir = $OdooDataPath
admin_passwd = $MasterPassword
max_cron_threads = 0
workers = 0
proxy_mode = False
"@ | Set-Content -LiteralPath $ConfigPath -Encoding UTF8
    } else {
        $CurrentConfig = Get-Content -LiteralPath $ConfigPath -Raw
        $UpdatedConfig = [regex]::Replace($CurrentConfig, '(?m)^db_password\s*=\s*False\s*$', 'db_password =')
        $UpdatedConfig = [regex]::Replace($UpdatedConfig, '(?m)^dbfilter\s*=.*$', 'dbfilter = ^smb_os_dev$')
        if ($UpdatedConfig -ne $CurrentConfig) {
            $UpdatedConfig | Set-Content -LiteralPath $ConfigPath -Encoding UTF8
        }
    }

    & uv pip freeze --python $PythonPath | Set-Content -LiteralPath (Join-Path $StatePath 'installed-requirements.txt') -Encoding UTF8
    if ($LASTEXITCODE -ne 0) { throw 'Dependency version recording failed.' }
    if ($Mode -eq 'prepare') {
        Write-Output "Prepared isolated Odoo development environment at $StatePath"
        exit 0
    }

    $OdooArguments = @((Join-Path $WorkspacePath 'odoo-bin'), '-c', $ConfigPath, '--http-port', $HttpPort, '--without-demo=true')
    if ($Mode -eq 'test') {
        $RunId = '{0}-{1}-{2}' -f (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssfffZ'), $PID, [guid]::NewGuid().ToString('N').Substring(0, 8)
        $TestLogPath = Join-Path $StatePath "test-$RunId.log"
        $TestSummaryPath = Join-Path $StatePath "test-$RunId.summary.json"
        $TestTags = ($ModuleNames | ForEach-Object { '/' + $_ }) -join ','
        $OdooArguments += @('-d', 'smb_os_test', '--db-filter', '^smb_os_test$', '-i', $Modules, '-u', $Modules, '--test-tags', $TestTags, '--stop-after-init', '--logfile', $TestLogPath)
        Write-Output "Test log: $TestLogPath"
    } else {
        $OdooArguments += @('-d', 'smb_os_dev', '--db-filter', '^smb_os_dev$', '-i', $Modules, '-u', $Modules, '--logfile', (Join-Path $StatePath 'server.log'))
    }
    & $PythonPath @OdooArguments
    $OdooExitCode = $LASTEXITCODE
    if ($Mode -eq 'test') {
        $SummaryArguments = @('--log', $TestLogPath, '--summary', $TestSummaryPath, '--exit-code', $OdooExitCode)
        foreach ($ModuleName in $ModuleNames) { $SummaryArguments += @('--module', $ModuleName) }
        & $PythonPath (Join-Path $PSScriptRoot 'verify_test_log.py') @SummaryArguments
        exit $LASTEXITCODE
    }
    exit $OdooExitCode
} finally {
    Pop-Location
}
