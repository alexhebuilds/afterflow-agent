"""Playwright's isolated real server. Never provisions accounts in the application DB."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ["DATABASE_URL"] = os.environ.get(
    "E2E_DATABASE_URL",
    "postgresql+psycopg:///traceweave_e2e",
)
if not os.environ["DATABASE_URL"].rsplit("/", 1)[-1].endswith("_e2e"):
    raise RuntimeError("E2E database name must end in _e2e")
os.environ["UPLOAD_DIR"] = str(ROOT / "var/e2e-uploads")
os.environ["LLM_API_KEY"] = ""
os.environ["LLM_MODEL"] = ""
os.environ["APP_ENV"] = "test"

import uvicorn  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.auth import hash_password  # noqa: E402
from app.db import Base, SessionLocal, User, engine  # noqa: E402
from app.manage import ingest  # noqa: E402

command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
with engine.begin() as connection:
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
with SessionLocal.begin() as db:
    db.add(
        User(
            email="worker@e2e.test",
            name="验收工作人员",
            role="seller",
            password=hash_password("e2e-only-password"),
        )
    )

ingest(catalog_only=not (ROOT / "var/knowledge/s1-pro-zh.pdf").exists())
uvicorn.run("app.main:app", host="127.0.0.1", port=8002)
