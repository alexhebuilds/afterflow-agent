import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

# Tests always use a separate PostgreSQL database, never the application's data.
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg:///traceweave_test",
)
os.environ["LLM_API_KEY"] = ""
os.environ["LLM_MODEL"] = ""
os.environ["APP_ENV"] = "test"
os.environ["WORKER_ENABLED"] = "false"
os.environ["VIDEO_AUDIO_ASR_ENABLED"] = "false"
os.environ["CASE_INTEGRATION_MODE"] = "assisted"
if not os.environ["DATABASE_URL"].rsplit("/", 1)[-1].endswith("_test"):
    raise RuntimeError("TEST_DATABASE_URL database name must end in _test")

from app.config import get_settings  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def schema():
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    command.upgrade(config, "head")


@pytest.fixture(autouse=True)
def clean(schema, tmp_path):
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    get_settings().upload_dir = str(tmp_path / "uploads")
    yield


@pytest.fixture
def client():
    # No worker background loop: tests exercise explicit persistent jobs deterministically.
    return TestClient(app)
