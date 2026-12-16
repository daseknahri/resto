# Local dev-DB backup + restore drill (laptop only)

Scope: the **local development** database only (docker container
`resto-db-1`, db `resto_int_smoke` — the DB the local stack uses via
`rostoy-int-backend.bat` DATABASE_URL; the near-empty `resto` db in the
same container is not the stack DB). Never production, never the VPS, and nothing
is deleted by the backup script or the drill. Production backup/restore
remains `infra/coolify/backup_postgres.sh` + `restore_postgres.sh` with
the VPS cron install still owner-gated (BACKLOG R1).

## Scheduled backup (installed 16 Dec 2026)

- Script (source of truth): `infra/local/backup_dev_db.ps1` in this repo.
  Installed copy: `C:\Users\Yassi\rostoy-dev-backup\backup_dev_db.ps1`
  (stable path outside any worktree, so branch switches cannot break it).
- Task: `RostoyDevDbBackupDaily`, daily 03:30, runs as Yassi interactive:
  `powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\Users\Yassi\rostoy-dev-backup\backup_dev_db.ps1`
- Output: `C:\Users\Yassi\rostoy-dev-backups\rostoy-dev-YYYYMMDD-HHmmss.dump`
  (pg_dump custom format) + one `OK`/`FAIL` line per run in `backup.log`.
- No automatic rotation/deletion by design; prune old dumps by hand.
- Pre-existing stale one-time tasks `RostoyR4Backup{,2,3}` (Nov 2026,
  failed, no next run) were left untouched.

## Restore drill (rehearse into a scratch DB)

Restore into a **scratch** database in the same local container and
verify counts. The scratch DB is left in place afterwards (drop it by
hand when done — the drill itself deletes nothing):

```powershell
$dump = "rostoy-dev-YYYYMMDD-HHmmss.dump"   # pick from rostoy-dev-backups
docker cp "C:\Users\Yassi\rostoy-dev-backups\$dump" "resto-db-1:/tmp/$dump"
docker exec resto-db-1 createdb -U user resto_restore_drill
docker exec resto-db-1 pg_restore -U user -d resto_restore_drill --no-owner "/tmp/$dump"
docker exec resto-db-1 psql -U user -d resto_restore_drill -t -c "SELECT count(*) FROM information_schema.schemata;"
docker exec resto-db-1 psql -U user -d resto_int_smoke -t -c "SELECT count(*) FROM information_schema.schemata;"
```

Compare schema/table counts and a tenant row count between `resto_int_smoke` and
`resto_restore_drill`; they must match the dump-time state. Record the
drill date + counts in the completion record for the round that ran it.

## Drill log

- 16 Dec 2026: see `~/workspace/rostoy-waveM/completion-fixes2-2026-12-16.md`
  (VM record) for dump file, byte size, scratch DB name and verified counts.
