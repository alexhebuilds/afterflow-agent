"""Module 4 acceptance: classification, policy matching and turn tracking."""

import asyncio
import csv
from pathlib import Path

from fastapi.testclient import TestClient
from test_api import create, identify, post

from app.agent.emotion import advance_emotion_state, assess_emotion
from app.agent.response_variants import ACKNOWLEDGEMENT_VARIANTS
from app.main import app
from app.model import run_one

ROOT = Path(__file__).resolve().parents[2]
ANNOTATED_DATA = (
    ROOT
    / "data/reference/teammate_submission/simulated_data"
    / "安克客服对话300条模拟记录.csv"
)
GOLD_LEVEL = {
    "生气": "enraged",
    "不满": "dissatisfied",
    "轻微不满": "dissatisfied",
    "轻微生气": "dissatisfied",
}


def process(client, service):
    assert asyncio.run(run_one())
    return client.get(f"/api/services/{service['service_ref']}").json()


def send(client, service, content):
    response = post(
        client,
        f"/api/services/{service['service_ref']}/messages",
        {
            "content": content,
            "expected_version": service["version"],
            "use_images": False,
        },
    )
    assert response.status_code == 200, response.text
    return process(client, response.json())


def staff_detail(service_ref):
    staff = TestClient(app)
    identify(staff, "seller")
    response = staff.get(f"/api/services/{service_ref}")
    assert response.status_code == 200, response.text
    return staff, response.json()


def test_annotated_emotion_accuracy_meets_95_percent_gate():
    with ANNOTATED_DATA.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    outcomes = [
        (
            GOLD_LEVEL.get(row["情绪"], "neutral"),
            assess_emotion(row["用户消息"]).level,
        )
        for row in rows
    ]
    correct = sum(gold == predicted for gold, predicted in outcomes)
    assert len(outcomes) == 300
    assert correct / len(outcomes) >= 0.95


def test_compound_labels_urgency_and_policy_are_independent():
    assessment = assess_emotion(
        "体验太差了，你们就是垃圾！马上处理，否则我去12315投诉并曝光。"
    )
    assert assessment.level == "complaint_risk"
    assert set(assessment.labels) == {"dissatisfaction", "rage", "complaint_risk"}
    assert assessment.urgency == "high"

    state = advance_emotion_state(None, assessment, "message-1")
    assert state.strategy.code == "escalation_alert"
    assert state.strategy.handoff_required is True
    assert state.adjustment_lag_turns == 0
    assert state.effective_turn == state.turn == 1


def test_negation_information_requests_and_sarcasm_have_bounded_meanings():
    assert assess_emotion("我不是要投诉，只想问一下售后进度").level == "neutral"
    assert assess_emotion("12315投诉流程是什么？").level == "neutral"
    assert assess_emotion("再不处理我就去投诉").level == "complaint_risk"
    sarcastic = assess_emotion("呵呵，你们售后可真专业，又坏了还没人理")
    assert sarcastic.level == "dissatisfied"
    assert "dissatisfaction" in sarcastic.labels


def test_multiturn_strategy_changes_in_the_same_turn(client):
    identify(client)
    service = process(client, create(client, "T2080 这次体验很差，处理太慢了"))
    assert service["messages"][-1]["content"].startswith(
        ACKNOWLEDGEMENT_VARIANTS["zh"]["dissatisfied"]
    )
    _, detail = staff_detail(service["service_ref"])
    assert detail["staff"]["emotion"] == {
        "level": "dissatisfied",
        "labels": ["dissatisfaction"],
        "urgency": "normal",
        "transition": "initial",
        "strategy": "comfort_first",
        "queue_priority": 55,
        "turn": 1,
        "effective_turn": 1,
        "adjustment_lag_turns": 0,
    }

    service = send(client, service, "你们太垃圾了，马上给我处理")
    assert service["messages"][-1]["content"].startswith(
        ACKNOWLEDGEMENT_VARIANTS["zh"]["enraged"]
    )
    _, detail = staff_detail(service["service_ref"])
    emotion = detail["staff"]["emotion"]
    assert emotion["level"] == "enraged"
    assert emotion["urgency"] == "high"
    assert emotion["transition"] == "escalated"
    assert emotion["strategy"] == "rapid_resolution"
    assert emotion["turn"] == emotion["effective_turn"] == 2

    service = send(client, service, "好的，谢谢")
    _, detail = staff_detail(service["service_ref"])
    emotion = detail["staff"]["emotion"]
    assert emotion["level"] == "neutral"
    assert emotion["transition"] == "deescalated"
    assert emotion["strategy"] == "standard"
    assert emotion["turn"] == emotion["effective_turn"] == 3


def test_complaint_risk_replies_before_handoff_and_prioritizes_queue(client):
    identify(client)
    service = process(
        client,
        create(
            client,
            "T2080 又坏了，体验太差，你们就是垃圾！马上处理，"
            "否则我去12315投诉并曝光。",
        ),
    )
    assert service["handoff"] is True
    assert service["handoff_status"] == "queued"
    assert service["status"] == "waiting_human"
    assert "无需重复描述" in service["messages"][-1]["content"]
    assert service["run"]["run_status"] == "completed"
    assert service["run"]["public_stage"] == "waiting_human"
    assert service["emotion_tone"] == "neutral"
    assert service["digital_human_state"] == "comforting"

    staff, detail = staff_detail(service["service_ref"])
    emotion = detail["staff"]["emotion"]
    assert emotion["level"] == "complaint_risk"
    assert set(emotion["labels"]) == {"dissatisfaction", "rage", "complaint_risk"}
    assert emotion["urgency"] == "high"
    assert emotion["strategy"] == "escalation_alert"
    assert emotion["queue_priority"] == 100
    assert detail["staff"]["handoff_package"]["priority"] == 100
    assert detail["staff"]["handoff_package"]["pending_tasks"]
    assert detail["staff"]["handoff_sla"]["first_response_due_at"]
    assert detail["staff"]["handoff_sla"]["resolution_due_at"]
    queued = staff.get("/api/staff/services").json()
    item = next(row for row in queued if row["service_ref"] == service["service_ref"])
    assert item["emotion"]["queue_priority"] == 100
