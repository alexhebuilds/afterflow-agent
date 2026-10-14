"""Versioned, strict internal contracts. Models suggest; domain services decide."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

ConfidenceBps = Annotated[int, Field(ge=0, le=10000)]

Intent = Literal[
    "troubleshoot",
    "usage",
    "logistics",
    "after_sales",
    "policy",
    "complaint",
    "human_request",
    "unknown",
]
EmotionTier = Literal["neutral", "frustrated", "angry", "at_risk"]
DialogueAct = Literal[
    "greeting",
    "thanks",
    "acknowledgement",
    "issue",
    "follow_up",
    "unknown",
]
PublicStage = Literal[
    "accepted",
    "understanding",
    "confirming_product",
    "searching_guidance",
    "checking_order",
    "checking_policy",
    "preparing_next_step",
    "waiting_user",
    "waiting_human",
    "finished",
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IntentCandidate(Strict):
    intent: Intent
    action: Literal["none", "replenishment", "replacement", "refund"] = "none"
    confidence_bps: ConfidenceBps = 5000


class VisualObservation(Strict):
    region_label: str = Field(default="", max_length=80)
    description: str = Field(min_length=2, max_length=800)
    confidence_bps: ConfidenceBps = 5000


class Understanding(Strict):
    intents: list[IntentCandidate] = Field(min_length=1, max_length=8)
    dialogue_act: DialogueAct = "unknown"
    product_candidate: str | None = Field(default=None, max_length=80)
    symptom: str = Field(default="", max_length=2000)
    order_ref: str | None = Field(default=None, max_length=64)
    country: str | None = Field(default=None, max_length=20)
    seller: str | None = Field(default=None, max_length=200)
    sn: str | None = Field(default=None, max_length=100)
    safety: bool = False
    human_requested: bool = False
    emotion_tier: EmotionTier = "neutral"
    locale: Literal["zh-CN", "en"] = "zh-CN"
    observations: list[str] = Field(default_factory=list, max_length=12)
    visual_observations: list[VisualObservation] = Field(default_factory=list, max_length=6)
    missing_info: list[str] = Field(default_factory=list, max_length=8)
    field_confidences_bps: dict[str, ConfidenceBps] = Field(default_factory=dict)


class OrderInput(Strict):
    agent_role: Literal["order"] = "order"
    grant_id: str
    order_ref: str
    line_id: str | None = None


class KnowledgeInput(Strict):
    agent_role: Literal["knowledge"] = "knowledge"
    product: str
    query: str = Field(max_length=2000)
    tried_step_ids: list[str] = Field(default_factory=list)


class RuleInput(Strict):
    agent_role: Literal["rule"] = "rule"
    action: Literal["none", "replenishment", "replacement", "refund"]
    task_id: str


TaskInput = Annotated[OrderInput | KnowledgeInput | RuleInput, Field(discriminator="agent_role")]


class AgentDelegation(Strict):
    delegation_id: str
    session_id: str
    parent_run_id: str
    service_task_id: str
    agent_version: str = "bounded-agents.v1"
    input_hash: str
    input_evidence_version: int
    expected_task_version: int
    controller_version: int
    parent_lease_epoch: str
    task_input: TaskInput
    dependency_result_refs: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    allowed_tool_ids: list[str]
    budget_ref: str
    deadline_at: str
    checkpoint_ref: str | None = None


class OrderLine(Strict):
    line_id: str
    sku: str | None = None
    product: str | None = None
    purchase_date: str | None = None
    warranty_end_date: str | None = None
    package_id: str | None = None
    tracking_status: str | None = None
    delivery_status: Literal["delivered", "not_delivered", "unknown"]
    dataset_sha256: str = ""
    source_row: int | None = None


class OrderResult(Strict):
    agent_role: Literal["order"] = "order"
    status: Literal["found", "not_found", "error", "verification_required"]
    grant_id: str
    lines: list[OrderLine] = Field(default_factory=list)
    observed_at: str


class KnowledgeResult(Strict):
    agent_role: Literal["knowledge"] = "knowledge"
    status: Literal["supported", "no_answer", "error"]
    product: str
    sources: list[dict] = Field(default_factory=list)
    sop_id: str | None = None
    step_index: int | None = None
    source_ids: list[str] = Field(default_factory=list)


class RuleDecision(Strict):
    agent_role: Literal["rule"] = "rule"
    status: Literal["eligible", "blocked", "needs_input", "manual_review"]
    action: Literal["none", "replenishment", "replacement", "refund"]
    reason_codes: list[str]
    missing_fields: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    policy_version: str = "competition-after-sales.v1"
    rule_package_id: str | None = None


class GateResult(Strict):
    risk: Literal["informational", "guidance", "transactional", "safety"]
    score_bps: int = Field(ge=0, le=10000)
    threshold_bps: int = Field(ge=0, le=10000)
    decision: Literal["allow", "clarify", "handoff", "block"]
    reason_codes: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    calibration_version: str


Result = Annotated[OrderResult | KnowledgeResult | RuleDecision, Field(discriminator="agent_role")]


class AgentResult(Strict):
    result_id: str
    version: int = 1
    delegation_id: str
    attempt_id: str
    parent_run_id: str
    input_hash: str
    input_evidence_version: int
    status: Literal["completed", "needs_input", "conflict", "failed", "cancelled"]
    result: Result
    tool_run_refs: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)


class ExpertPlan(Strict):
    tool_id: Literal[
        "lookup_order",
        "lookup_logistics",
        "retrieve_knowledge",
        "evaluate_case_eligibility",
        "check_warranty",
        "validate_dealer",
    ]


class KnowledgeSelection(Strict):
    source_ids: list[str] = Field(max_length=5)
    sop_id: str | None = None


class ResponseState(Strict):
    content: str = Field(min_length=1, max_length=16000)
    response_type: Literal[
        "text",
        "clarification",
        "troubleshoot_guide",
        "action_confirm",
        "escalation",
    ]
    locale: Literal["zh-CN", "en"] = "zh-CN"
    emotion_tone: EmotionTier = "neutral"
    question_id: str | None = None
    next_action: Literal[
        "none",
        "reply",
        "provide_evidence",
        "follow_step",
        "review_proposal",
        "wait_human",
        "open_source",
    ]
    next_action_ref: str | None = None
    evidence_refs: list[str] = Field(default_factory=list)
    claim_evidence_bindings: list[dict] = Field(default_factory=list)
    commitment_level: Literal[
        "informational",
        "candidate",
        "confirmed_fact",
        "recorded",
        "externally_verified",
    ] = "informational"
    action_card_ref: str | None = None
    public_stage: PublicStage


class MaterialInput(Strict):
    expected_version: int = Field(ge=1)
    field: Literal[
        "product",
        "order_ref",
        "line_id",
        "received",
        "country",
        "seller",
        "sn",
        "address",
        "purchase_proof",
        "fault_evidence",
    ]
    value: str = Field(min_length=1, max_length=400)
    # Address input is a redacted summary/reference, never a raw shipping address.
    redacted: bool = False


class StepFeedback(Strict):
    expected_version: int = Field(ge=1)
    task_id: str
    step_id: str
    result: Literal["resolved", "not_resolved", "not_tried", "unsafe"]


class GrantInput(Strict):
    expected_version: int = Field(ge=1)
    order_ref: str = Field(min_length=1, max_length=64)
    proof_id: str
    verification_note: str = Field(min_length=5, max_length=1000)


class CaseConfirmation(Strict):
    expected_version: int = Field(ge=1)
    proposal_id: str
    proposal_hash: str
    confirmation_token: str = Field(min_length=20, max_length=200)
    confirmed: Literal[True]


class ConfirmationChallenge(Strict):
    expected_version: int = Field(ge=1)
    proposal_id: str
    proposal_hash: str


class RunControl(Strict):
    expected_version: int = Field(ge=1)
    run_id: str
    expected_run_version: int = Field(ge=1)


class CaseReview(Strict):
    expected_version: int = Field(ge=1)
    case_id: str
    case_version: int = Field(ge=1)
    action: Literal["claim", "request_material", "reject", "release"]
    note: str = Field(min_length=5, max_length=2000)


class SOPCondition(Strict):
    field: str = Field(min_length=1, max_length=60)
    operator: Literal["exists", "eq", "in"]
    value: str | list[str] | bool | None = None


class SOPStep(Strict):
    instruction: str = Field(min_length=5, max_length=1500)
    expected_observation: str = Field(min_length=2, max_length=800)
    stop_condition: str = Field(min_length=2, max_length=800)
    source_id: str
    preconditions: list[SOPCondition] = Field(default_factory=list, max_length=10)
    next_by_result: dict[
        Literal["resolved", "not_resolved", "not_tried", "unsafe"],
        int | Literal["complete", "handoff"],
    ] = Field(default_factory=dict)


class SOPPublish(Strict):
    product: str = Field(min_length=4, max_length=80)
    title: str = Field(min_length=2, max_length=160)
    symptoms: list[str] = Field(min_length=1, max_length=10)
    steps: list[SOPStep] = Field(min_length=1, max_length=5)
    source_ids: list[str] = Field(min_length=1, max_length=10)
    countries: list[str] = Field(default_factory=list, max_length=30)
    channels: list[str] = Field(default_factory=list, max_length=30)
    effective_from: datetime = Field(default_factory=lambda: datetime.now(UTC))
    effective_to: datetime | None = None


class GovernanceReview(Strict):
    expected_version: int = Field(ge=1)
    decision: Literal["approve", "reject"]
    note: str = Field(min_length=5, max_length=2000)


class RuleActionConfig(Strict):
    enabled: bool = True
    required_fields: list[str] = Field(default_factory=list, max_length=20)
    manual_review: bool = False
    manual_review_reason: str = Field(
        default="CONFIGURED_MANUAL_REVIEW",
        min_length=3,
        max_length=80,
        pattern=r"^[A-Z][A-Z0-9_]*$",
    )
    blocked_reason: str = Field(
        default="ACTION_DISABLED_BY_POLICY",
        min_length=3,
        max_length=80,
        pattern=r"^[A-Z][A-Z0-9_]*$",
    )


class RulePackageCreate(Strict):
    name: str = Field(min_length=2, max_length=100)
    version: str = Field(min_length=1, max_length=40)
    products: list[str] = Field(default_factory=list, max_length=100)
    countries: list[str] = Field(default_factory=list, max_length=100)
    channels: list[str] = Field(default_factory=list, max_length=100)
    effective_from: datetime = Field(default_factory=lambda: datetime.now(UTC))
    effective_to: datetime | None = None
    rules: dict[
        Literal["none", "replenishment", "replacement", "refund"],
        RuleActionConfig,
    ] = Field(min_length=1)


class ExternalCaseSubmit(Strict):
    expected_version: int = Field(ge=1)
    case_id: str
    case_version: int = Field(ge=1)


class ExternalCaseSync(Strict):
    expected_version: int = Field(ge=1)
    case_id: str
    case_version: int = Field(ge=1)


class ExternalCaseResult(Strict):
    external_case_ref: str = Field(min_length=1, max_length=120)
    status: Literal["accepted", "in_progress", "completed", "rejected"]
    provider_event_id: str | None = Field(default=None, max_length=160)
    verified_at: datetime | None = None


class PurchaseVerification(Strict):
    expected_version: int = Field(ge=1)
    proof_id: str
    product: str
    country: str = Field(min_length=2, max_length=20)
    seller_name: str = Field(min_length=1, max_length=200)
    purchase_date: str
    warranty_end_date: str | None = None
    policy_source_id: str | None = None
    verification_note: str = Field(min_length=5, max_length=1000)


class SatisfactionInput(Strict):
    expected_version: int = Field(ge=1)
    score: int = Field(ge=1, le=5)
    nps_score: Literal["promoter", "passive", "detractor"] = "passive"
