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
from app.db import (  # noqa: E402
    Base,
    Chunk,
    Document,
    SandboxOrder,
    SandboxOrderLine,
    SessionLocal,
    User,
    engine,
)
from app.manage import ingest  # noqa: E402

command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
with engine.begin() as connection:
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
with SessionLocal.begin() as db:
    db.add_all([
        User(
            email="worker@e2e.test",
            name="验收工作人员",
            role="seller",
            password=hash_password("e2e-only-password"),
        ),
        User(
            email="reviewer@e2e.test",
            name="验收审核员",
            role="seller",
            password=hash_password("e2e-reviewer-password"),
        ),
    ])

ingest(catalog_only=not (ROOT / "var/knowledge/s1-pro-zh.pdf").exists())
with SessionLocal.begin() as db:
    db.add(Document(
        id="e2e-official-fixture", title="隔离验收：滤网操作来源", kind="manual",
        url="https://service.eufy.com/", sha256="a" * 64, product_numbers=["T2080"],
    ))
    db.add(SandboxOrder(
        order_ref="E2E-ORDER-ONLY", data_classification="contract_fixture",
        dataset_sha256="a" * 64,
    ))
    db.flush()
    db.add(Chunk(
        id="e2e-official-fixture:1", document_id="e2e-official-fixture", page=1,
        content="清洁滤网后，应等待滤网完全干燥，再重新安装滤网。",
    ))
    db.add(SandboxOrderLine(
        id="e2e-line-only", order_ref="E2E-ORDER-ONLY", source_row=2,
        sku="T2080", product_description="隔离验收 S1 Pro 扫地机器人",
        purchase_date="2026-01-01", warranty_end_date="2027-01-01",
        tracking_number="E2E-PACKAGE-ONLY", tracking_status="in transit",
    ))
uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.environ.get("E2E_PORT", "8002")))
