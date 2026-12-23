#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Backup PostgreSQL from a Coolify-managed container.

Usage:
  backup_postgres.sh --resource-uuid <uuid> [options]
  backup_postgres.sh --container <postgres-container-name> [options]

Options:
  --resource-uuid <uuid>   Coolify resource UUID (used to auto-detect postgres container)
  --container <name>       Explicit postgres container name
  --db-name <name>         Database name (default: POSTGRES_DB env or kepoli_platform)
  --db-user <name>         Database user for pg_dump (default: POSTGRES_USER env or kepoli_user)
  --output-dir <path>      Backup output directory (default: /var/backups/kepoli)
  --retention-days <days>  Remove older backups (default: 14)
  --no-prune               Skip old-backup cleanup
  --dry-run                Print actions only
  -h, --help               Show help
EOF
}

RESOURCE_UUID=""
POSTGRES_CONTAINER=""
DB_NAME="${POSTGRES_DB:-kepoli_platform}"
DB_USER="${POSTGRES_USER:-kepoli_user}"
OUTPUT_DIR="/var/backups/kepoli"
RETENTION_DAYS=14
PRUNE=1
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --resource-uuid)
      RESOURCE_UUID="${2:-}"
      shift 2
      ;;
    --container)
      POSTGRES_CONTAINER="${2:-}"
      shift 2
      ;;
    --db-name)
      DB_NAME="${2:-}"
      shift 2
      ;;
    --db-user)
      DB_USER="${2:-}"
      shift 2
      ;;
    --output-dir)
      OUTPUT_DIR="${2:-}"
      shift 2
      ;;
    --retention-days)
      RETENTION_DAYS="${2:-}"
      shift 2
      ;;
    --no-prune)
      PRUNE=0
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage
      exit 2
      ;;
  esac
done

# Heavy24-E: DB_NAME/DB_USER are interpolated into a container sh -lc and
# into the backup filename -- identifier-validate like restore does.
if [[ ! "$DB_NAME" =~ ^[A-Za-z0-9_]+$ ]]; then
  echo "Unsafe --db-name. Use letters/numbers/underscore only." >&2; exit 2
fi
if [[ ! "$DB_USER" =~ ^[A-Za-z0-9_]+$ ]]; then
  echo "Unsafe --db-user. Use letters/numbers/underscore only." >&2; exit 2
fi
if ! [[ "$RETENTION_DAYS" =~ ^[0-9]+$ ]]; then
  echo "Unsafe --retention-days. Use a non-negative integer." >&2; exit 2
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "docker command not found." >&2
  exit 1
fi

detect_container() {
  if [[ -n "$POSTGRES_CONTAINER" ]]; then
    echo "$POSTGRES_CONTAINER"
    return 0
  fi

  local matches
  if [[ -n "$RESOURCE_UUID" ]]; then
    matches="$(docker ps --format '{{.Names}}' | grep -E "^postgres-${RESOURCE_UUID}-" || true)"
  else
    matches="$(docker ps --format '{{.Names}}' | grep -E "^postgres-" || true)"
  fi

  local count
  count="$(echo "$matches" | awk 'NF>0{c++} END{print c+0}')"
  if [[ "$count" -eq 0 ]]; then
    echo "No running postgres container found. Pass --container explicitly." >&2
    exit 1
  fi
  if [[ "$count" -gt 1 ]]; then
    echo "Multiple postgres containers found. Pass --container explicitly." >&2
    echo "$matches" >&2
    exit 1
  fi
  echo "$matches"
}

POSTGRES_CONTAINER="$(detect_container)"

mkdir -p "$OUTPUT_DIR"
# Heavy24-E: the dump holds every tenant's PII + password hashes; keep the
# directory and files owner-only (default umask made them world-readable).
chmod 700 "$OUTPUT_DIR" 2>/dev/null || true
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="${OUTPUT_DIR}/${DB_NAME}_${TIMESTAMP}.dump"
CHECKSUM_FILE="${BACKUP_FILE}.sha256"
# Write to .partial first: a failed/truncated dump (disk full, container
# killed) previously left a fresh-mtime .dump that the freshness probe
# counted as a good backup for 26h, and retention could then prune the
# last verified copy. Only a verified dump is published under .dump.
PARTIAL_FILE="${BACKUP_FILE}.partial"
trap 'rm -f "$PARTIAL_FILE"' EXIT

echo "Postgres container: $POSTGRES_CONTAINER"
echo "Database: $DB_NAME"
echo "Output: $BACKUP_FILE"

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "[dry-run] docker exec \"$POSTGRES_CONTAINER\" pg_dump ..."
  exit 0
fi

umask 077
docker exec "$POSTGRES_CONTAINER" sh -lc "pg_dump -U \"$DB_USER\" -d \"$DB_NAME\" --format=custom --no-owner --no-privileges" > "$PARTIAL_FILE"

if [[ ! -s "$PARTIAL_FILE" ]]; then
  echo "Backup failed: dump is empty." >&2; exit 1
fi
# Verify the archive is readable before publishing (parity with the local
# dev backup script, which already did this; prod did not).
docker exec -i "$POSTGRES_CONTAINER" sh -lc "pg_restore --list" < "$PARTIAL_FILE" > /dev/null
chmod 600 "$PARTIAL_FILE"
mv "$PARTIAL_FILE" "$BACKUP_FILE"
trap - EXIT

if command -v sha256sum >/dev/null 2>&1; then
  # Basename only, so the checksum still verifies after the pair is moved
  # offsite (the stored absolute path broke sha256sum -c elsewhere).
  (cd "$OUTPUT_DIR" && sha256sum "$(basename "$BACKUP_FILE")") > "$CHECKSUM_FILE"
elif command -v shasum >/dev/null 2>&1; then
  (cd "$OUTPUT_DIR" && shasum -a 256 "$(basename "$BACKUP_FILE")") > "$CHECKSUM_FILE"
else
  echo "No sha256 tool found; checksum skipped."
fi
chmod 600 "$CHECKSUM_FILE" 2>/dev/null || true

if [[ "$PRUNE" -eq 1 ]]; then
  find "$OUTPUT_DIR" -type f -name "${DB_NAME}_*.dump" -mtime +"$RETENTION_DAYS" -delete || true
  find "$OUTPUT_DIR" -type f -name "${DB_NAME}_*.dump.sha256" -mtime +"$RETENTION_DAYS" -delete || true
fi

echo "Backup completed."
echo "Restore command example:"
echo "  ./infra/coolify/restore_postgres.sh --container \"$POSTGRES_CONTAINER\" --backup-file \"$BACKUP_FILE\" --db-name \"$DB_NAME\" --db-user \"$DB_USER\" --admin-user \"$DB_USER\""
