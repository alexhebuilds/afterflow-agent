"""Public snapshot and event contracts; private run/evidence fields stay in staff projection."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.agent.schemas import PublicStage


class RunView(BaseModel):
    run_id: str
    run_version: int
    run_attempt_id: str | None
    run_status: Literal["pending", "running", "completed", "failed", "cancelled", "superseded"]
    public_stage: PublicStage


class TaskView(BaseModel):
    id: str
    kind: str
    title: str
    detail: str
    status: str
    resolution: str
    version: int
    origin: str


class MessageView(BaseModel):
    id: str
    role: Literal["buyer", "ai", "human", "system"]
    content: str
    citations: list[dict]
    attachment_refs: list[str] = Field(default_factory=list)
    created_at: datetime


class AttachmentView(BaseModel):
    id: str
    name: str
    mime: str
    size: int
    url: str
    created_at: datetime


class EventView(BaseModel):
    id: int
    kind: str
    detail: str
    created_at: datetime


class ProposalReview(BaseModel):
    product: str
    order_ref: str | None
    line_id: str | None
    address_summary: str
    sn_summary: str | None
    materials: list[str]
    integration_mode: Literal["assisted", "sandbox", "external"]


class ChallengeView(BaseModel):
    token: str
    expires: str


class ActionOption(BaseModel):
    value: str | int
    label: str
    package: str | None = None


class ActionCard(BaseModel):
    id: str
    kind: Literal["field", "step", "proposal", "satisfaction"]
    field: str | None = None
    options: list[ActionOption] = Field(default_factory=list)
    task_id: str | None = None
    step_id: str | None = None
    instruction: str | None = None
    expected_observation: str | None = None
    stop_condition: str | None = None
    hash: str | None = None
    summary: str | None = None
    action: str | None = None
    expires: str | None = None
    review: ProposalReview | None = None


class CaseView(BaseModel):
    id: str
    case_ref: str
    status: str
    version: int
    integration_mode: Literal["assisted", "sandbox", "external"]
    action_type: str
    summary: str
    latest_note: str | None = None
    reviewer_owned: bool = False


class ServiceSummaryView(BaseModel):
    service_ref: str
    title: str
    product: str
    status: str
    next_action: str
    version: int
    created_at: datetime
    updated_at: datetime
    handoff: bool
    automation_outcome: str | None
    handoff_status: str
    conversation_status: str


class EmotionView(BaseModel):
    level: Literal["neutral", "dissatisfied", "enraged", "complaint_risk"]
    labels: list[Literal["dissatisfaction", "rage", "complaint_risk"]]
    urgency: Literal["normal", "medium", "high", "critical"]
    transition: Literal["initial", "steady", "escalated", "deescalated"]
    strategy: Literal[
        "standard",
        "comfort_first",
        "rapid_resolution",
        "escalation_alert",
    ]
    queue_priority: int = Field(ge=0, le=100)
    turn: int = Field(ge=0)
    effective_turn: int = Field(ge=0)
    adjustment_lag_turns: Literal[0] = 0


class StaffServiceSummaryView(ServiceSummaryView):
    emotion: EmotionView


class ServiceView(ServiceSummaryView):
    messages: list[MessageView]
    tasks: list[TaskView]
    attachments: list[AttachmentView]
    events: list[EventView]
    rating: int | None
    can_reply: bool
    run: RunView | None
    action_card: ActionCard | None
    emotion_tone: str = "neutral"
    digital_human_state: Literal["idle", "comforting"] = "idle"
    cases: list[CaseView]
    case_status: str
    approval_status: str
    staff: dict | None = None


class ChangePayload(BaseModel):
    state_version: int
    description: str
    run_id: str | None = None
    run_version: int | None = None
    run_status: str | None = None
    public_stage: PublicStage | None = None


class EventEnvelope(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    event_id: int
    session_ref: str
    event_type: str
    audience: Literal["buyer", "staff"]
    created_at: datetime
    payload: ChangePayload


class Problem(BaseModel):
    type: str = "about:blank"
    title: str
    status: int
    detail: str
    instance: str
    code: str
