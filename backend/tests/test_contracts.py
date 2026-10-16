"""Published schemas must validate runtime projections and generated consumer types."""

import importlib.util
import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from test_api import act, create, identify

from app.agent.views import EventEnvelope
from app.db import Event, SessionLocal
from app.main import app

ROOT = Path(__file__).resolve().parents[2]


def generated_models():
    path = ROOT / "docs/contracts/generated/python/models.py"
    spec = importlib.util.spec_from_file_location("generated_contracts", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_generated_snapshot_and_problem_match_v1_http(client):
    identify(client)
    service = create(client, "S1 Pro 查保修")
    actual = client.get(f"/api/v1/services/{service['service_ref']}").json()
    generated_models().ServiceView.model_validate(actual)
    response = client.post(
        f"/api/v1/services/{service['service_ref']}/materials",
        json={"unexpected": "private input"},
    )
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    generated_models().Problem.model_validate(response.json())
    assert "private input" not in response.text


def test_event_schema_and_generated_consumer_accept_persisted_payload(client):
    identify(client)
    service = create(client)
    with SessionLocal() as db:
        row = db.query(Event).first()
        payload = EventEnvelope(
            event_id=row.id,
            session_ref=service["service_ref"],
            event_type=row.kind,
            audience="buyer",
            created_at=row.created_at,
            payload=row.payload,
        ).model_dump(mode="json")
    schema = json.loads((ROOT / "docs/contracts/events/changed.schema.json").read_text())
    Draft202012Validator(schema).validate(payload)
    generated_models().EventEnvelope.model_validate(payload)


def test_generated_staff_queue_contract_includes_current_user_ownership(client):
    identify(client)
    service = create(client)
    staff = TestClient(app)
    identify(staff, "seller")
    response = act(staff, service, "takeover")
    assert response.status_code == 200

    actual = staff.get("/api/v1/staff/services").json()[0]
    projected = generated_models().StaffServiceSummaryView.model_validate(actual)
    assert projected.owned_by_me is True
    assert projected.lease_active is True
    assert projected.queue_status.value == "owned_by_me"
