import sys
from pathlib import Path
import uuid
import psycopg2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings
import app.db as db_mod
import app.bootstrap as bootstrap_mod
import app.main as main_mod
import app.services.processor as processor_mod


@pytest.fixture()
def isolated_db(monkeypatch):
    schema = f"test_ivd_{uuid.uuid4().hex[:10]}"
    raw_url = settings.database_url or settings.sqlalchemy_database_url.replace("postgresql+psycopg2://", "postgresql://")
    raw_conn = psycopg2.connect(raw_url)
    raw_conn.autocommit = True
    try:
        with raw_conn.cursor() as cur:
            cur.execute(f"CREATE SCHEMA {schema}")
    finally:
        raw_conn.close()

    test_engine = create_engine(
        settings.sqlalchemy_database_url,
        pool_pre_ping=True,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    monkeypatch.setattr(db_mod, "engine", test_engine)
    monkeypatch.setattr(db_mod, "SessionLocal", TestSessionLocal)
    monkeypatch.setattr(main_mod, "engine", test_engine)
    monkeypatch.setattr(bootstrap_mod, "SessionLocal", TestSessionLocal)
    monkeypatch.setattr(processor_mod, "SessionLocal", TestSessionLocal)

    try:
        yield {
            "schema": schema,
            "engine": test_engine,
            "SessionLocal": TestSessionLocal,
            "raw_url": raw_url,
        }
    finally:
        test_engine.dispose()
        cleanup_conn = psycopg2.connect(raw_url)
        cleanup_conn.autocommit = True
        try:
            with cleanup_conn.cursor() as cur:
                cur.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        finally:
            cleanup_conn.close()


@pytest.fixture()
def client(isolated_db):
    with TestClient(main_mod.app) as test_client:
        yield test_client


def auth_headers_for(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
