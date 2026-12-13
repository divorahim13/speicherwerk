param(
    [string]$PgBin = 'C:\Program Files\PostgreSQL\16\bin',
    [string]$OutputDirectory = (Join-Path (Get-Location) 'work')
)

$ErrorActionPreference = 'Stop'
$resolvedOutput = [System.IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Force -Path $resolvedOutput | Out-Null
$stamp = Get-Date -Format 'yyyyMMddHHmmss'
$dbName = "sw_drill_$stamp"
$dumpFile = Join-Path $resolvedOutput "sw_drill_$stamp.dump"
$common = @('-h', '127.0.0.1', '-p', '55432', '-U', 'swlocal')

& (Join-Path $PgBin 'pg_dump.exe') @common '-d' 'postgres' '-Fc' '-f' $dumpFile
if ($LASTEXITCODE -ne 0) { throw 'Backup failed.' }
& (Join-Path $PgBin 'createdb.exe') @common $dbName
if ($LASTEXITCODE -ne 0) { throw 'Could not create separate restore database.' }
& (Join-Path $PgBin 'pg_restore.exe') @common '-d' $dbName '--no-owner' '--exit-on-error' $dumpFile
if ($LASTEXITCODE -ne 0) { throw 'Restore failed.' }

$checks = @(
    @('asset_revisions','id'),
    @('snapshots','id'),
    @('prices','snapshot_id,start_utc'),
    @('telemetry','event_id'),
    @('runs','id'),
    @('sw_workspaces','id'),
    @('sw_memberships','workspace_id,issuer,subject'),
    @('sw_private_assets','workspace_id,id'),
    @('sw_private_snapshots','workspace_id,id'),
    @('sw_private_prices','workspace_id,snapshot_id,start_utc'),
    @('sw_private_runs','workspace_id,id'),
    @('sw_invitations','token_hash'),
    @('sw_web_sessions','token_hash'),
    @('sw_backtests','workspace_id,id'),
    @('sw_backtest_days','workspace_id,backtest_id,day'),
    @('sw_audit_events','workspace_id,id')
)
foreach ($item in $checks) {
    $table = $item[0]
    $key = $item[1]
    $query = "SELECT count(*) || ':' || md5(coalesce(string_agg(row_to_json(t)::text, '' ORDER BY $key),'')) FROM $table t"
    $original = & (Join-Path $PgBin 'psql.exe') @common '-d' 'postgres' '-At' '-c' $query
    if ($LASTEXITCODE -ne 0) { throw "Source check failed for $table" }
    $restored = & (Join-Path $PgBin 'psql.exe') @common '-d' $dbName '-At' '-c' $query
    if ($LASTEXITCODE -ne 0) { throw "Restore check failed for $table" }
    if ($original -ne $restored) { throw "Data changed since backup or restore mismatch for $table" }
    Write-Output "$table matched $original"
}
Write-Output "Restore database: $dbName"
Write-Output "Backup file: $dumpFile"
