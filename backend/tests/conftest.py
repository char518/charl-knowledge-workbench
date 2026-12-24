import os
import shutil
import tempfile

TEST_DIR = tempfile.mkdtemp(prefix="rag-v3-tests-")
os.environ["DATA_DIR"] = TEST_DIR
os.environ["DB_PATH"] = os.path.join(TEST_DIR, "rag.db")
os.environ["MILVUS_URI"] = os.path.join(TEST_DIR, "milvus.db")
os.environ["VECTOR_BACKEND"] = "sqlite"
os.environ["SEED"] = "0"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "TestAdminPass123!"
os.environ["SEED_DEMO_USERS"] = "0"
os.environ["LLM_ENABLED"] = "0"
os.environ["EMBEDDING_PROVIDER"] = "hash"
os.environ["CORS_ORIGINS"] = "http://localhost:5173"

import pytest
from fastapi.testclient import TestClient

from app import ratelimit
from app.main import app

# 默认关闭限流，避免用例间相互触发 429；限流专项用例自行开启
ratelimit.ENABLED = False

ADMIN_PASSWORD = "TestAdminPass123!"


@pytest.fixture(scope="session")
def client():
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def auth_headers(token: str):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session")
def admin_token(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["token"]
