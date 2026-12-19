<#
.SYNOPSIS
  Local dev-DB backup for Kepoli (laptop only — never production).

.DESCRIPTION
  Dumps the local development Postgres database (docker container
  resto-db-1, db "resto_int_smoke" — the DB the local stack actually
  uses via rostoy-int-backend.bat DATABASE_URL — user "user") to
  C:\Users\Yassi\rostoy-dev-backups\rostoy-dev-YYYYMMDD-HHmmss.dump
  and appends one line to backup.log next to the dumps.

  Installed as scheduled task "RostoyDevDbBackupDaily" (daily 03:30,
  interactive user Yassi) on 16 Dec 2026 — see
  infra/local/RESTORE_DRILL.md for the install + restore-drill record.

  Safety rules (16 Dec task): LOCAL dev DB only, never prod, and this
  script never deletes anything — old dumps are rotated by hand.
  The dump runs inside the container (pg_dump ships with postgres:16);
  no host pg tools and no password on the command line (local trust
  inside the container socket).
#>
param(
  [string]$Container = "resto-db-1",
  [string]$DbName = "resto_int_smoke",
  [string]$DbUser = "user",
  [string]$OutputDir = "C:\Users\Yassi\rostoy-dev-backups"
)
$ErrorActionPreference = "Stop"

if (-not (Test-Path $OutputDir)) {
  New-Item -ItemType Directory -Path $OutputDir | Out-Null
}
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$fileName = "rostoy-dev-$stamp.dump"
$containerPath = "/tmp/$fileName"
$hostPath = Join-Path $OutputDir $fileName
$logPath = Join-Path $OutputDir "backup.log"

try {
  docker exec $Container pg_isready -U $DbUser -d $DbName | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "pg_isready failed for $Container/$DbName" }

  docker exec $Container pg_dump -U $DbUser -d $DbName -Fc -f $containerPath
  if ($LASTEXITCODE -ne 0) { throw "pg_dump failed (exit $LASTEXITCODE)" }

  docker cp "${Container}:$containerPath" $hostPath
  if ($LASTEXITCODE -ne 0) { throw "docker cp failed (exit $LASTEXITCODE)" }

  $size = (Get-Item $hostPath).Length
  if ($size -le 0) { throw "dump file is empty: $hostPath" }

  # Verify the archive is readable (table of contents) before claiming success.
  docker exec $Container pg_restore --list $containerPath | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "pg_restore --list verification failed" }

  $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') OK $fileName bytes=$size container=$Container db=$DbName"
  Add-Content -Path $logPath -Value $line
  Write-Output $line
} catch {
  $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') FAIL $($_.Exception.Message)"
  Add-Content -Path $logPath -Value $line
  Write-Error $line
  exit 1
}
