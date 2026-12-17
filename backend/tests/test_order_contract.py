import pytest

from app.agent.tools import ToolExecutionError, parse_external_order_payload


def test_external_order_contract_adds_local_metadata():
    result = parse_external_order_payload(
        {"status": "found", "lines": []}, grant_id="grant-1", observed_at="2026-12-17T00:00:00+00:00"
    )
    assert result.grant_id == "grant-1"
    assert result.observed_at.startswith("2026-")


def test_external_order_contract_rejects_invalid_lines():
    with pytest.raises(ToolExecutionError, match="ORDER_SCHEMA_INVALID"):
        parse_external_order_payload(
            {"status": "found", "lines": [{"line_id": "missing-required-fields"}]},
            grant_id="grant-1", observed_at="2026-12-17T00:00:00+00:00",
        )
