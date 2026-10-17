"""Public snapshot and event contracts; private run/evidence fields stay in staff projection."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.agent.schemas import PublicStage
from app.agent.statuses import (
    ApprovalStatus,
    AutomationOutcome,
    CaseStatus,
    ConversationStatus,
    HandoffStatus,
    ServiceStatus,
    TaskPhase,
    TaskStatus,
)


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
    status: TaskStatus
    phase: TaskPhase | None = None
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


class DealerCardField(BaseModel):
    name: Literal[
        "product",
        "order_ref",
        "country",
        "seller",
        "purchase_date",
        "purchase_proof",
    ]
    label: str
    input_type: Literal["readonly", "country", "text", "date", "attachment"]
    value: str | None = None
    status: Literal["confirmed", "suggested", "missing"]
    source: Literal["current_service", "extracted", "saved_preference", "missing"]
    required: bool = False
    editable: bool = True


class ActionCard(BaseModel):
    id: str
    kind: Literal["field", "dealer", "step", "proposal", "satisfaction"]
    title: str | None = None
    field: str | None = None
    question: str | None = None
    fields: list[DealerCardField] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    can_remember: bool = False
    memory_notice: str | None = None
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
    status: CaseStatus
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
    status: ServiceStatus
    next_action: str
    latest_reply: str | None = None
    version: int
    created_at: datetime
    updated_at: datetime
    handoff: bool
    automation_outcome: AutomationOutcome | None
    handoff_status: HandoffStatus
    conversation_status: ConversationStatus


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
    purchase_review: dict | None = None
    owned_by_me: bool
    lease_active: bool
    queue_status: Literal[
        "none",
        "queued",
        "active",
        "resolved",
        "cancelled",
        "waiting",
        "owned_by_me",
        "owned_by_other",
        "inactive",
    ]
    queue_priority: int = Field(ge=0, le=100)
    escalation_level: int = Field(ge=0)
    first_response_due_at: datetime | None = None
    resolution_due_at: datetime | None = None


class CareItemView(BaseModel):
    service_ref: str
    title: str
    kind: str | None = None
    status: ServiceStatus | TaskStatus | None = None
    handoff_status: HandoffStatus | None = None
    created_at: str | None = None
    updated_at: str | None = None


class CareCardView(BaseModel):
    """会话启动时的业务记录关怀快照；买家侧投影，不含内部判断。"""

    open_tasks: list[CareItemView] = Field(default_factory=list)
    recent_resolutions: list[CareItemView] = Field(default_factory=list)
    follow_ups: list[CareItemView] = Field(default_factory=list)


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
    care_card: CareCardView | None = None
    cases: list[CaseView]
    case_status: CaseStatus | Literal["none"]
    approval_status: ApprovalStatus
    staff: dict | None = None


class TicketDepositView(BaseModel):
    """工单沉淀节点响应投影：子图执行结果、沉淀状态快照或幂等重放。"""

    status: str
    reason: str = ""
    session_id: str | None = None
    service_ref: str | None = None
    screen: dict = Field(default_factory=dict)
    ticket_count: int = 0
    tickets: list[dict] = Field(default_factory=list)
    skipped: list[dict] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    redaction_summary: dict = Field(default_factory=dict)
    persisted: dict = Field(default_factory=dict)
    documents: list[dict] = Field(default_factory=list)
    document_ids: list[str] = Field(default_factory=list)
    visibility: str | None = None
    vector_moved: bool | None = None
    updated_at: str | None = None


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
