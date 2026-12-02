#!/usr/bin/env bash

set -euo pipefail
umask 077

cd "$(dirname "$0")/.."

BACKUP_DIR="backups"
TIMESTAMP=$(date -u +"%Y%m%dT%H%M%SZ")
BACKUP_FILE="${BACKUP_DIR}/pipelineguard_${TIMESTAMP}.dump"
META_FILE="${BACKUP_DIR}/pipelineguard_${TIMESTAMP}.meta"

mkdir -p "$BACKUP_DIR"

TEMP_FILE=$(mktemp "${BACKUP_FILE}.XXXXXX")
trap 'rm -f "$TEMP_FILE"' EXIT

# Record backup start
START_EPOCH=$(date +%s)
START_TIME=$(date -u +"%Y-%m-%dT%H:%M:%SZ")

echo "[INFO] Backup started: $START_TIME"

# Create database dump
docker compose exec -T db sh -c '
    pg_dump \
        -U "$POSTGRES_USER" \
        -d "$POSTGRES_DB" \
        -Fc
' > "$TEMP_FILE"

# Check archive readability
docker compose exec -T db pg_restore --list \
    < "$TEMP_FILE" > /dev/null

mv "$TEMP_FILE" "$BACKUP_FILE"

# Record backup completion
END_EPOCH=$(date +%s)
END_TIME=$(date -u +"%Y-%m-%dT%H:%M:%SZ")

DURATION=$((END_EPOCH - START_EPOCH))
CHECKSUM=$(sha256sum "$BACKUP_FILE" | awk '{print $1}')

# Save backup metadata
cat > "$META_FILE" <<EOF
backup_file=$BACKUP_FILE
backup_type=logical
backup_format=custom
snapshot_time_estimate=$START_TIME
snapshot_epoch_estimate=$START_EPOCH
backup_completed=$END_TIME
backup_duration_seconds=$DURATION
sha256=$CHECKSUM
EOF

echo "[OK] Backup created: $BACKUP_FILE"
echo "[OK] Metadata: $META_FILE"
echo "[INFO] Duration: ${DURATION}s"

ls -lh "$BACKUP_FILE"
