import os
import re
import psycopg
import yaml

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from datetime import datetime, timezone
from fastapi import Depends, FastAPI, HTTPException, File, UploadFile
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from contextlib import asynccontextmanager

DATABASE_URL = os.environ["DATABASE_URL"]
TENANTS = {
    "token-a": {"id": "A", "plan": "Free", "limit": 2},
    "token-b": {"id": "B", "plan": "Pro", "limit": 5},
}

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield

app = FastAPI(
    title="PipelineGuard MVP",
    lifespan=lifespan
)

security = HTTPBearer(auto_error=False)

def current_tenant(
    credentials: HTTPAuthorizationCredentials | None = Depends(security)
):
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid API token",
            headers={"WWW-Authenticate": "Bearer"}
        )

    tenant = TENANTS.get(credentials.credentials)

    if tenant is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid API token",
            headers={"WWW-Authenticate": "Bearer"}
        )

    return tenant

def connect():
    return psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row,
        connect_timeout=5
    )

def analyze(document):
    findings = []

    def visit(value):
        if isinstance(value, dict):
            image = value.get("image")
            if isinstance(image, dict):
                image = image.get("name")
            if isinstance(image, str) and image.endswith(":latest"):
                findings.append("MUTABLE_IMAGE_TAG")
            for key, child in value.items():
                if key == "script":
                    commands = child if isinstance(child, list) else [child]
                    for command in commands:
                        if isinstance(command, str) and re.search(r"\bcurl\b[^\n|]*\|\s*(?:ba)?sh\b", command):
                            findings.append("PIPED_SHELL")
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
        elif isinstance(value, str) and "docker:dind" in value:
            findings.append("DIND_USAGE")

    visit(document)
    return findings


def serialize(row):
    result = dict(row)
    result["created_at"] = result["created_at"].astimezone(
        timezone.utc
    ).isoformat()
    return result

@app.get("/me")
def me(tenant=Depends(current_tenant)):
    with connect() as db:
        used = db.execute(
            """
            SELECT COUNT(*) AS used
            FROM scans
            WHERE tenant_id = %s
            """,
            (tenant["id"],)
        ).fetchone()["used"]

    return {
        "tenant": tenant["id"],
        "plan": tenant["plan"],
        "limit": tenant["limit"],
        "used": used
    }

@app.post("/scans", status_code=201)
def create_scan(
    file: UploadFile = File(...),
    tenant=Depends(current_tenant)
):
    content = file.file.read(64 * 1024 + 1)

    if len(content) > 64 * 1024:
        raise HTTPException(413, "File too large (max 64 KB)")

    try:
        document = yaml.safe_load(content.decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError):
        raise HTTPException(400, "Invalid YAML")

    if not isinstance(document, dict):
        raise HTTPException(400, "Expected a YAML mapping")

    findings = analyze(document)
    created_at = datetime.now(timezone.utc)

    with connect() as db:
        db.execute(
            "SELECT pg_advisory_xact_lock(1, hashtext(%s))",
            (tenant["id"],)
        )

        used = db.execute(
            """
            SELECT COUNT(*) AS used
            FROM scans
            WHERE tenant_id = %s
            """,
            (tenant["id"],)
        ).fetchone()["used"]

        if used >= tenant["limit"]:
            raise HTTPException(409, "PLAN_LIMIT_REACHED")

        scan_id = db.execute(
            """
            INSERT INTO scans (
                tenant_id,
                filename,
                findings,
                created_at
            )
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (
                tenant["id"],
                file.filename,
                Jsonb(findings),
                created_at
            )
        ).fetchone()["id"]

    return {
        "id": scan_id,
        "tenant_id": tenant["id"],
        "filename": file.filename,
        "findings": findings,
        "created_at": created_at.isoformat()
    }

@app.get("/scans")
def list_scans(tenant=Depends(current_tenant)):
    with connect() as db:
        rows = db.execute(
            """
            SELECT *
            FROM scans
            WHERE tenant_id = %s
            ORDER BY id
            """,
            (tenant["id"],)
        ).fetchall()

    return [serialize(row) for row in rows]


@app.get("/scans/{scan_id}")
def get_scan(scan_id: int, tenant=Depends(current_tenant)):
    with connect() as db:
        row = db.execute(
            """
            SELECT *
            FROM scans
            WHERE id = %s AND tenant_id = %s
            """,
            (scan_id, tenant["id"])
        ).fetchone()

    if row is None:
        raise HTTPException(404, "Scan not found")

    return serialize(row)

def init_db():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS scans (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                findings JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)

        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_scans_tenant_id_id
            ON scans (tenant_id, id)
        """)