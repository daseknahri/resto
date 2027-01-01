param(
    [int]$ExpectPassed = -1,
    [int]$ExpectSkipped = -1,
    [int]$Chunks = 4,
    [int]$Port = 5437,
    [switch]$DryRun,
    [switch]$Resume
)
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$py = 'C:\Users\Yassi\Documents\resto\backend\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }
$runnerArgs = @("$root\scripts\recount\recount.py", '--chunks', $Chunks, '--port', $Port)
if ($ExpectPassed -ge 0) { $runnerArgs += @('--expect-passed', $ExpectPassed) }
if ($ExpectSkipped -ge 0) { $runnerArgs += @('--expect-skipped', $ExpectSkipped) }
if ($DryRun) { $runnerArgs += '--dry-run' }
if ($Resume) { $runnerArgs += '--resume' }
& $py @runnerArgs
exit $LASTEXITCODE
