import os

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://outreachos:outreachos@localhost:5434/outreachos_test")
os.environ["APP_ENV"] = "test"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["APOLLO_API_KEY"] = ""
os.environ["EMAIL_TRANSPORT"] = "dev_sink"
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://localhost:6380/15")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

import app.models  # noqa: E402,F401
from app.core.db import Base, SessionLocal, engine  # noqa: E402
from app.core.ratelimit import get_redis  # noqa: E402
from app.main import app  # noqa: E402
from app.workers.celery_app import celery_app  # noqa: E402

celery_app.conf.task_always_eager = True
celery_app.conf.task_eager_propagates = True


@pytest.fixture(scope="session", autouse=True)
def _schema():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture(autouse=True)
def _clean():
    yield
    with engine.begin() as conn:
        tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    try:
        get_redis().flushdb()
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


def _signup(client: TestClient, email: str, company: str = "Acme Analytics") -> dict:
    r = client.post("/api/v1/auth/register", json={
        "email": email, "password": "CorrectHorse9Battery", "full_name": "Test User", "company_name": company})
    assert r.status_code == 201, r.text
    data = r.json()
    client.headers["X-Workspace-Id"] = data["workspaces"][0]["id"]
    return data


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def user_a(client):
    return _signup(client, "alice@acmeco.io")


@pytest.fixture
def make_client():
    clients = []

    def _make(email: str, company: str = "Other Co"):
        c = TestClient(app)
        clients.append(c)
        data = _signup(c, email, company)
        return c, data

    yield _make
    for c in clients:
        c.close()


def add_verified_domain(db, workspace_id, domain: str, provider: str = "dev_sink"):
    """Test helper: a sending domain already verified with `provider` for this workspace."""
    from datetime import UTC, datetime

    from app.models import SendingDomain

    d = SendingDomain(workspace_id=workspace_id, domain=domain, provider=provider, status="verified",
                      provider_identity_id=f"id-{domain}", simulated=provider == "dev_sink",
                      verified_at=datetime.now(UTC), dns_records=[])
    db.add(d)
    db.commit()
    return d
