# PipelineGuard MVP

A minimal multi-tenant SaaS API for static security checks
on GitLab CI YAML manifests.

## Technology Stack

- Python
- FastAPI
- PostgreSQL 18
- Psycopg 3
- Docker
- Docker Compose

## Run

Prepare the environment variables:

```bash
cp .env.example .env
```

Build and start the application:

```bash
docker compose up -d --build
```

Check the container status:

```bash
docker compose ps
```

The application and PostgreSQL run in separate containers.
PostgreSQL data is stored in a persistent Docker volume.
The database is accessible through the internal Docker network.

API documentation: http://localhost:8080/docs

## Demo Tenants

| Tenant | API Token | Plan | Scan Limit |
|--------|-----------|------|------------|
| A | token-a | Free | 2 |
| B | token-b | Pro | 5 |

These are deliberately hard-coded test credentials.

## API Examples

Get tenant information:

```bash
curl -s http://localhost:8080/me \
  -H 'Authorization: Bearer token-a'
```

Upload and analyze a YAML manifest:

```bash
curl -i -X POST http://localhost:8080/scans \
  -H 'Authorization: Bearer token-a' \
  -F 'file=@03-dind.yml'
```

Get all scan reports:

```bash
curl -s http://localhost:8080/scans \
  -H 'Authorization: Bearer token-b'
```

Get a specific scan report:

```bash
curl -s http://localhost:8080/scans/1 \
  -H 'Authorization: Bearer token-a'
```

## Database Access

Connect to PostgreSQL:

```bash
docker compose exec db psql -U pipelineguard -d pipelineguard
```

Display all stored records:

```bash
docker compose exec db psql \
  -U pipelineguard -d pipelineguard \
  -c "SELECT * FROM scans ORDER BY id;"
```

## Acceptance Tests

1. Both tenants can create and read their own scans.
2. Tenant B creates a scan. Tenant A receives HTTP 404
   when requesting its ID. Tenant B can still read the scan.
3. Tenant A can create two scans and receives HTTP 409
   on the third request. Its used quota remains equal to 2.
4. Tenant B can create up to five scans.
5. Application data persists after container recreation.
6. Application data can be recovered from a database backup.

The scanner is a demonstration of security rules,
not a complete security analyzer. No user-supplied YAML
is executed.

## Backup and Recovery

PostgreSQL logical backup and recovery are implemented
using the native pg_dump and pg_restore utilities.

Backups are stored on the host machine, separately from
the PostgreSQL Docker volume.

### Create a Backup

Create the backup directory:

```bash
mkdir -p backups
```

Record the backup start time in UTC:

```bash
date -u
```

Create a logical backup in PostgreSQL custom format:

```bash
docker compose exec -T db pg_dump \
  -U pipelineguard \
  -d pipelineguard \
  -Fc > backups/pipelineguard.dump
```

Alternatively, use the automated backup script:

```bash
chmod +x scripts/backup.sh
./scripts/backup.sh
```

The script generates a timestamped database dump and
a metadata file containing backup information,
an estimated snapshot timestamp, backup duration,
and a SHA-256 checksum.

### Inspect the Backup

Check the backup file:

```bash
ls -lh backups/
file backups/pipelineguard.dump
```

Display the archive contents:

```bash
docker compose exec -T db pg_restore --list \
  < backups/pipelineguard.dump
```

### Backup Integrity Verification

Generate a SHA-256 checksum immediately after creating
the backup:

```bash
sha256sum backups/pipelineguard.dump \
  > backups/pipelineguard.dump.sha256
```

Verify the backup integrity before recovery:

```bash
sha256sum -c backups/pipelineguard.dump.sha256
```

Expected result:

```text
backups/pipelineguard.dump: OK
```

For backups created using the automated script,
the checksum can also be compared with the value
stored in the corresponding metadata file.

### Restore the Database

Stop the application to prevent concurrent database writes:

```bash
docker compose stop app
```

Restore the database from the backup:

```bash
docker compose exec -T db pg_restore \
  -U pipelineguard \
  -d pipelineguard \
  --clean \
  --if-exists \
  --single-transaction \
  --no-owner \
  --verbose \
  < backups/pipelineguard.dump
```

Start the application:

```bash
docker compose up -d app
```

Verify the recovered data:

```bash
docker compose exec db psql \
  -U pipelineguard -d pipelineguard \
  -c "SELECT * FROM scans ORDER BY id;"
```

## Disaster Recovery Experiment

This experiment demonstrates database backup, simulated
storage failure, data recovery, and application
functionality verification.

### Step 1. Prepare Test Data

Start with an empty database.

Create five scan records through the REST API:

- Tenant A: 1 record.
- Tenant B: 4 records.

Verify the records through the API:

```bash
curl -s http://localhost:8080/scans \
  -H 'Authorization: Bearer token-a'

curl -s http://localhost:8080/scans \
  -H 'Authorization: Bearer token-b'
```

### Step 2. Create a Backup

Create a database backup using the commands described
in the Backup and Recovery section.

Record the estimated snapshot timestamp and verify
the backup integrity.

The backup must contain five scan records.

### Step 3. Create Additional Records

Create two more scan records:

- Tenant A: 1 additional record.
- Tenant B: 1 additional record.

Verify that the application contains seven records.

```bash
docker compose exec db psql \
  -U pipelineguard -d pipelineguard \
  -c "SELECT * FROM scans ORDER BY id;"
```

### Step 4. Simulate Storage Failure

Record the failure start timestamp:

```bash
date -u
```

Remove the containers and their persistent volume:

```bash
docker compose down -v
```

WARNING: This command permanently deletes the PostgreSQL
working data volume. Use it only in the test environment.

Start the application with a clean volume:

```bash
docker compose up -d
```

Verify that the previous records are unavailable:

```bash
curl -s http://localhost:8080/scans \
  -H 'Authorization: Bearer token-a'

curl -s http://localhost:8080/scans \
  -H 'Authorization: Bearer token-b'
```

Expected result for both tenants:

```json
[]
```

### Step 5. Recover the Database

Stop the application:

```bash
docker compose stop app
```

Restore the backup created in Step 2:

```bash
docker compose exec -T db pg_restore \
  -U pipelineguard \
  -d pipelineguard \
  --clean \
  --if-exists \
  --single-transaction \
  --no-owner \
  --verbose \
  < backups/pipelineguard.dump
```

Start the application:

```bash
docker compose up -d app
```

If a timestamped backup was created, replace
backups/pipelineguard.dump with the corresponding file.

### Step 6. Verify Recovered Data

Retrieve the scan reports of both tenants:

```bash
curl -s http://localhost:8080/scans \
  -H 'Authorization: Bearer token-a'

curl -s http://localhost:8080/scans \
  -H 'Authorization: Bearer token-b'
```

Verify that:

- All five original records are recovered.
- Their contents match the original records.
- Both records created after the backup are absent.
- Tenant data isolation is preserved.

### Step 7. Verify Application Functionality

Create a new scan record:

```bash
curl -i -X POST http://localhost:8080/scans \
  -H 'Authorization: Bearer token-a' \
  -F 'file=@01-safe.yml'
```

Retrieve the newly created record using its returned ID:

```bash
curl -s http://localhost:8080/scans/6 \
  -H 'Authorization: Bearer token-a'
```

The ID is expected to be 6 in this clean test scenario.
Use the actual ID returned by the POST request.

Record the recovery completion timestamp after
successfully verifying both read and write operations:

```bash
date -u
```