"""Service behavior contract loading, prompt compilation and response gates."""

import pytest

from app.agent.behavior_contract import (
    BehaviorContractError,
    behavior_contract_ref,
    compile_structured_prompt,
    public_service_standards,
    service_behavior_contract,
    validate_response_behavior,
)
from app.agent.schemas import ResponseState, Understanding
from app.model import graph_error_code


def response(**updates):
    values = {
        "content": "请确认当前最主要的使用现象。",
        "response_type": "clarification",
        "locale": "zh-CN",
        "next_action": "reply",
        "public_stage": "waiting_user",
    }
    values.update(updates)
    return ResponseState(**values)


def test_contract_is_versioned_and_prompt_profiles_are_resolved():
    contract = service_behavior_contract()
    reference = behavior_contract_ref()

    assert contract.contract_id == "traceweave-agent-service-behavior"
    assert contract.version == "1.0.0"
    assert reference["contract_id"] == contract.contract_id
    assert reference["version"] == contract.version
    assert len(reference["sha256"]) == 64
    assert len({rule.id for rule in contract.rules}) == len(contract.rules)

    prompt = compile_structured_prompt(Understanding, "Extract the current request.")
    assert f"{contract.contract_id}@{contract.version}" in prompt
    assert "SB-01:" in prompt
    assert "SB-03:" in prompt
    assert "SB-04:" in prompt
    assert "SB-07:" not in prompt
    assert '"title": "Understanding"' in prompt
    assert prompt.endswith("Registered task instruction:\nExtract the current request.")


def test_public_projection_covers_contract_without_exposing_prompt_instructions():
    contract = service_behavior_contract()
    projection = public_service_standards().model_dump()

    assert projection["schema_version"] == "service-standards.v1"
    assert projection["contract"] == behavior_contract_ref()
    assert projection["max_questions_per_response"] == 1
    assert {item["id"] for item in projection["rules"]} == {
        rule.id for rule in contract.rules
    }
    assert projection["manual_policy"]["when_unavailable"]
    assert "instruction" not in str(projection)
    assert "Return ONLY JSON" not in str(projection)


def test_response_gate_enforces_one_question_and_handoff_visibility():
    validate_response_behavior(
        response(),
        card=None,
        citations=[],
        handoff_requested=False,
    )

    with pytest.raises(BehaviorContractError, match="question limit"):
        validate_response_behavior(
            response(content="产品是什么？现在什么现象？"),
            card=None,
            citations=[],
            handoff_requested=False,
        )

    with pytest.raises(BehaviorContractError, match="queued handoff"):
        validate_response_behavior(
            response(),
            card=None,
            citations=[],
            handoff_requested=True,
        )

    validate_response_behavior(
        response(
            content="已记录请求，等待工作人员接手。",
            response_type="escalation",
            next_action="wait_human",
            public_stage="waiting_human",
        ),
        card=None,
        citations=[],
        handoff_requested=True,
    )


def test_response_gate_requires_grounded_troubleshooting():
    guide = response(
        content="请按手册重新安装进水口护盖，并告诉我是否仍漏水。",
        response_type="troubleshoot_guide",
        next_action="follow_step",
        claim_evidence_bindings=[
            {
                "claim_type": "troubleshooting",
                "support_status": "supported",
                "evidence_refs": ["manual-1"],
            }
        ],
    )

    with pytest.raises(BehaviorContractError, match="published citations"):
        validate_response_behavior(
            guide,
            card={"kind": "step"},
            citations=[],
            handoff_requested=False,
        )

    validate_response_behavior(
        guide,
        card={"kind": "step"},
        citations=[{"id": "manual-1", "title": "Manual"}],
        handoff_requested=False,
    )


def test_response_gate_keeps_business_action_as_candidate():
    proposal = response(
        content="请核对并确认登记。",
        response_type="action_confirm",
        next_action="review_proposal",
        commitment_level="candidate",
        action_card_ref="proposal-1",
    )
    validate_response_behavior(
        proposal,
        card={"id": "proposal-1", "kind": "proposal"},
        citations=[],
        handoff_requested=False,
    )

    with pytest.raises(BehaviorContractError, match="current proposal card"):
        validate_response_behavior(
            proposal,
            card=None,
            citations=[],
            handoff_requested=False,
        )


def test_behavior_violation_has_a_stable_worker_error_code():
    assert (
        graph_error_code(BehaviorContractError("invalid response"))
        == "RESPONSE_CONTRACT_INVALID"
    )
