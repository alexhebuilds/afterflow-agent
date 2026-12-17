"""Versioned, strict internal contracts. Models suggest; domain services decide."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ConfidenceBps = Annotated[int, Field(ge=0, le=10000)]
ScoreKind = Literal["rank_score", "model_confidence", "calibrated_probability"]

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
EmotionLevel = Literal["neutral", "dissatisfied", "enraged", "complaint_risk"]
EmotionSignal = Literal["dissatisfaction", "rage", "complaint_risk"]
UrgencyLevel = Literal["normal", "medium", "high", "critical"]
EmotionTransition = Literal["initial", "steady", "escalated", "deescalated"]
EmotionStrategyCode = Literal[
    "standard",
    "comfort_first",
    "rapid_resolution",
    "escalation_alert",
]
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


class EmotionDimensions(Strict):
    dissatisfaction_bps: ConfidenceBps = 0
    rage_bps: ConfidenceBps = 0
    complaint_risk_bps: ConfidenceBps = 0


class EmotionAssessment(Strict):
    schema_version: Literal["emotion-assessment.v1"] = "emotion-assessment.v1"
    level: EmotionLevel = "neutral"
    dimensions: EmotionDimensions = Field(default_factory=EmotionDimensions)
    labels: list[EmotionSignal] = Field(default_factory=list, max_length=3)
    urgency: UrgencyLevel = "normal"
    evidence: list[str] = Field(default_factory=list, max_length=12)
    classifier_version: str = Field(min_length=3, max_length=80)


class EmotionStrategy(Strict):
    code: EmotionStrategyCode
    response_priority: int = Field(ge=0, le=100)
    queue_priority: int = Field(ge=0, le=100)
    max_clarification_questions: int = Field(ge=0, le=2)
    preserve_context: Literal[True] = True
    handoff_required: bool = False


class EmotionState(Strict):
    schema_version: Literal["emotion-state.v1"] = "emotion-state.v1"
    assessment: EmotionAssessment
    previous_level: EmotionLevel | None = None
    transition: EmotionTransition
    strategy: EmotionStrategy
    turn: int = Field(ge=1)
    effective_turn: int = Field(ge=1)
    adjustment_lag_turns: Literal[0] = 0
    history: list[dict] = Field(default_factory=list, max_length=50)


class IntentCandidate(Strict):
    intent: Intent
    action: Literal["none", "repair", "replenishment", "replacement", "refund"] = "none"
    request_item_id: str | None = Field(default=None, max_length=64)
    route_key: str | None = Field(default=None, max_length=80)
    confidence_bps: ConfidenceBps = 5000
    score_kind: ScoreKind = "model_confidence"
    calibration_version: str | None = Field(default=None, max_length=80)
    priority: int = Field(default=50, ge=0, le=100)
    evidence_refs: list[str] = Field(default_factory=list, max_length=12)
    key_fields: dict[str, str] = Field(default_factory=dict)
    dependencies: list[str] = Field(default_factory=list, max_length=12)
    depends_on_request_item_ids: list[str] = Field(default_factory=list, max_length=12)
    mutex_group: str | None = Field(default=None, max_length=80)
    missing_fields: list[str] = Field(default_factory=list, max_length=12)


class ProductCategoryCandidate(Strict):
    category: str = Field(min_length=1, max_length=120)
    confidence_bps: ConfidenceBps
    visual_cues: list[str] = Field(default_factory=list, max_length=8)


class MaterialAnalysis(Strict):
    """Per-image routing result from primary understanding or compact OCR fallback."""

    attachment_index: int = Field(ge=0, le=7)
    material_type: Literal[
        "product_photo",
        "fault_photo",
        "product_label",
        "purchase_proof",
        "order_or_logistics",
        "package_contents",
        "other_document",
        "unclear",
    ]
    confidence_bps: ConfidenceBps = 5000
    category_candidates: list[ProductCategoryCandidate] = Field(
        default_factory=list,
        max_length=3,
    )
    product_names: list[str] = Field(default_factory=list, max_length=8)
    visible_text: str | None = Field(default=None, max_length=2000)
    order_ref: str | None = Field(default=None, max_length=64)
    country: str | None = Field(default=None, max_length=20)
    seller: str | None = Field(default=None, max_length=200)
    purchase_date: str | None = Field(
        default=None,
        max_length=10,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    )
    sn: str | None = Field(default=None, max_length=100)


class ProductCandidate(Strict):
    product_number: str = Field(min_length=2, max_length=80)
    product_id: str | None = Field(default=None, max_length=160)
    product_name: str = Field(min_length=1, max_length=200)
    category: str = Field(default="", max_length=120)
    confidence_bps: ConfidenceBps
    score_kind: Literal["rank_score"] = "rank_score"
    matched_terms: list[str] = Field(default_factory=list, max_length=12)
    evidence_refs: list[str] = Field(default_factory=list, max_length=12)


class VisualProductCandidate(ProductCandidate):
    retrieval_version: str = Field(min_length=3, max_length=80)
    visual_cues: list[str] = Field(default_factory=list, max_length=12)


class ProductResolution(Strict):
    status: Literal["resolved", "needs_clarification", "no_match"]
    product_number: str | None = Field(default=None, max_length=80)
    reason_codes: list[str] = Field(default_factory=list, max_length=12)
    candidate_product_numbers: list[str] = Field(default_factory=list, max_length=20)


class FaultCandidate(Strict):
    fault_type: str = Field(min_length=2, max_length=120)
    label: str = Field(min_length=1, max_length=120)
    confidence_bps: ConfidenceBps
    score_kind: Literal["rank_score"] = "rank_score"
    matched_terms: list[str] = Field(default_factory=list, max_length=12)
    evidence_refs: list[str] = Field(default_factory=list, max_length=12)


class RouteDecision(Strict):
    schema_version: Literal["route-decision.v1"] = "route-decision.v1"
    rules_version: str = Field(min_length=1, max_length=80)
    request_item_id: str = Field(min_length=1, max_length=64)
    intent: Intent
    route_key: str = Field(min_length=1, max_length=80)
    route_id: str = Field(min_length=1, max_length=80)
    status: Literal["routed", "needs_input", "manual_review"]
    service_path: str = Field(min_length=1, max_length=120)
    region_id: str | None = Field(default=None, max_length=80)
    order_lookup_status: Literal[
        "found",
        "not_found",
        "error",
        "verification_required",
        "not_checked",
    ]
    dealer_authorization: Literal[
        "authorized",
        "unauthorized",
        "ambiguous",
        "unknown",
        "not_checked",
    ]
    reason_codes: list[str] = Field(default_factory=list, max_length=12)
    required_fields: list[str] = Field(default_factory=list, max_length=12)


class VisualRegion(Strict):
    x_bps: ConfidenceBps
    y_bps: ConfidenceBps
    width_bps: ConfidenceBps
    height_bps: ConfidenceBps

    @model_validator(mode="after")
    def within_image(self):
        if self.x_bps + self.width_bps > 10000 or self.y_bps + self.height_bps > 10000:
            raise ValueError("visual region must stay within normalized image bounds")
        return self


class VisualObservation(Strict):
    observation_type: Literal[
        "fault_area",
        "error_code",
        "product_identity",
        "safety_hazard",
        "material",
        "damage",
        "part_presence",
        "package_contents",
        "motion",
        "state_transition",
        "intermittent_fault",
        "audio_event",
        "unclear",
    ] = "fault_area"
    region_label: str = Field(default="", max_length=80)
    description: str = Field(min_length=2, max_length=800)
    quality: Literal["clear", "unclear", "target_missing", "unreadable"] = "clear"
    visible_text: str | None = Field(default=None, max_length=300)
    product_number: str | None = Field(default=None, max_length=80)
    part_id: str | None = Field(default=None, max_length=100)
    part_name: str | None = Field(default=None, max_length=160)
    damage_type: Literal[
        "none",
        "crack",
        "dent",
        "scratch",
        "breakage",
        "deformation",
        "corrosion",
        "leak",
        "burn",
        "contamination",
        "missing",
        "unknown",
    ] = "none"
    severity: Literal["none", "cosmetic", "functional", "safety", "unknown"] = "none"
    presence: Literal["present", "absent", "not_visible", "uncertain"] = "uncertain"
    coverage: Literal["full", "partial", "detail", "unknown"] = "unknown"
    view_label: str | None = Field(default=None, max_length=80)
    attachment_index: int = Field(default=0, ge=0, le=7)
    region: VisualRegion | None = None
    start_timestamp_ms: int | None = Field(default=None, ge=0, le=60000)
    end_timestamp_ms: int | None = Field(default=None, ge=0, le=60000)
    motion_phase: str | None = Field(default=None, max_length=120)
    audio_cue: str | None = Field(default=None, max_length=200)
    causal_relation: str | None = Field(default=None, max_length=300)
    confidence_bps: ConfidenceBps = 5000

    @model_validator(mode="after")
    def valid_time_range(self):
        if (
            self.start_timestamp_ms is not None
            and self.end_timestamp_ms is not None
            and self.end_timestamp_ms < self.start_timestamp_ms
        ):
            raise ValueError("visual observation end must not precede start")
        return self


class VisualEvidence(VisualObservation):
    observation_id: str = Field(min_length=8, max_length=80)
    attachment_ref: str = Field(min_length=1, max_length=80)
    frame_index: int | None = Field(default=None, ge=0, le=7)
    media_timestamp_ms: int | None = Field(default=None, ge=0, le=60000)


class MaterialIntake(Strict):
    """Compact visual intake used when the full turn-understanding contract fails.

    Values extracted here are candidates scoped to the current service. They do not
    establish order ownership, seller authorization, warranty, or action eligibility.
    """

    material_analyses: list[MaterialAnalysis] = Field(min_length=1, max_length=8)
    order_ref: str | None = Field(default=None, max_length=64)
    country: str | None = Field(default=None, max_length=20)
    seller: str | None = Field(default=None, max_length=200)
    purchase_date: str | None = Field(
        default=None,
        max_length=10,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    )
    sn: str | None = Field(default=None, max_length=100)
    field_confidences_bps: dict[str, ConfidenceBps] = Field(default_factory=dict)


class Understanding(Strict):
    intents: list[IntentCandidate] = Field(min_length=1, max_length=8)
    rules_version: str = Field(default="", max_length=80)
    dialogue_act: DialogueAct = "unknown"
    product_candidate: str | None = Field(default=None, max_length=80)
    product_candidates: list[ProductCandidate] = Field(default_factory=list, max_length=20)
    visual_product_candidates: list[VisualProductCandidate] = Field(
        default_factory=list,
        max_length=20,
    )
    material_analyses: list[MaterialAnalysis] = Field(default_factory=list, max_length=8)
    product_resolution: ProductResolution | None = None
    fault_candidates: list[FaultCandidate] = Field(default_factory=list, max_length=20)
    symptom: str = Field(default="", max_length=2000)
    order_ref: str | None = Field(default=None, max_length=64)
    country: str | None = Field(default=None, max_length=20)
    seller: str | None = Field(default=None, max_length=200)
    purchase_date: str | None = Field(
        default=None,
        max_length=10,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    )
    sn: str | None = Field(default=None, max_length=100)
    safety: bool = False
    human_requested: bool = False
    emotion_tier: EmotionTier = "neutral"
    locale: Literal["zh-CN", "en"] = "zh-CN"
    response_language: str = Field(
        default="zh-CN",
        min_length=2,
        max_length=35,
        pattern=r"^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*$",
        description="BCP-47 language of the user's current message.",
    )
    observations: list[str] = Field(default_factory=list, max_length=12)
    visual_observations: list[VisualObservation] = Field(default_factory=list, max_length=12)
    missing_info: list[str] = Field(default_factory=list, max_length=8)
    field_confidences_bps: dict[str, ConfidenceBps] = Field(default_factory=dict)


class NormalizedFact(Strict):
    field: Literal[
        "product",
        "symptom",
        "order_ref",
        "country",
        "seller",
        "purchase_date",
        "sn",
        "visual_observation",
    ]
    raw_value: str = Field(min_length=1, max_length=2000)
    normalized_value: str = Field(min_length=1, max_length=2000)
    status: Literal["confirmed", "inferred", "conflict"]
    evidence_refs: list[str] = Field(min_length=1, max_length=12)


class ControlledProductContext(Strict):
    product_id: str = Field(min_length=1, max_length=160)
    pn: str | None = Field(default=None, max_length=80)
    product_name: str = Field(min_length=1, max_length=200)
    category_path: list[str] = Field(default_factory=list, max_length=8)
    profile_version: str = Field(min_length=8, max_length=80)
    source_page_ref: str | None = Field(default=None, max_length=1000)
    evidence_ref: str = Field(min_length=8, max_length=240)
    binding_kind: Literal["controlled_catalog"] = "controlled_catalog"


class NormalizedRequest(Strict):
    schema_version: Literal["normalized-request.v1"] = "normalized-request.v1"
    rules_version: str = Field(default="", max_length=80)
    source_message_id: str
    attachment_refs: list[str] = Field(default_factory=list, max_length=8)
    input_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    locale: Literal["zh-CN", "en"] = "zh-CN"
    response_language: str = Field(default="zh-CN", min_length=2, max_length=35)
    objective: str = Field(min_length=1, max_length=2000)
    dialogue_act: DialogueAct = "unknown"
    intents: list[IntentCandidate] = Field(min_length=1, max_length=8)
    product_candidates: list[ProductCandidate] = Field(default_factory=list, max_length=20)
    visual_product_candidates: list[VisualProductCandidate] = Field(
        default_factory=list,
        max_length=20,
    )
    product_resolution: ProductResolution | None = None
    fault_candidates: list[FaultCandidate] = Field(default_factory=list, max_length=20)
    visual_evidence: list[VisualEvidence] = Field(default_factory=list, max_length=12)
    route_decisions: list[RouteDecision] = Field(default_factory=list, max_length=8)
    facts: list[NormalizedFact] = Field(default_factory=list, max_length=24)
    product_context: ControlledProductContext | None = None
    retrieval_queries: list[str] = Field(default_factory=list, max_length=4)
    tool_parameter_candidates: dict[str, str] = Field(default_factory=dict)
    clarification_fields: list[str] = Field(default_factory=list, max_length=12)
    safety: bool = False
    human_requested: bool = False
    emotion_tier: EmotionTier = "neutral"
    emotion: EmotionAssessment | None = None


class OrderInput(Strict):
    agent_role: Literal["order"] = "order"
    grant_id: str
    order_ref: str
    line_id: str | None = None
    skill_instructions: list[str] = Field(default_factory=list, max_length=4)
    skill_refs: list[str] = Field(default_factory=list, max_length=4)


class KnowledgeInput(Strict):
    agent_role: Literal["knowledge"] = "knowledge"
    product: str
    product_id: str | None = Field(default=None, max_length=160)
    query: str = Field(max_length=2000)
    locale: Literal["zh-CN", "en"] = "zh-CN"
    tried_step_ids: list[str] = Field(default_factory=list)
    skill_instructions: list[str] = Field(default_factory=list, max_length=4)
    skill_refs: list[str] = Field(default_factory=list, max_length=4)


class RuleInput(Strict):
    agent_role: Literal["rule"] = "rule"
    action: Literal["none", "repair", "replenishment", "replacement", "refund"]
    task_id: str
    skill_instructions: list[str] = Field(default_factory=list, max_length=4)
    skill_refs: list[str] = Field(default_factory=list, max_length=4)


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


class DiagnosticHypothesis(Strict):
    hypothesis_id: str = Field(min_length=8, max_length=80)
    title: str = Field(min_length=2, max_length=240)
    product: str = Field(min_length=1, max_length=80)
    symptom_summary: str = Field(min_length=1, max_length=1000)
    sop_refs: list[str] = Field(default_factory=list, max_length=8)
    status: Literal["open", "supported", "ruled_out", "needs_expert"] = "open"
    supporting_evidence_refs: list[str] = Field(default_factory=list, max_length=20)
    contradicting_evidence_refs: list[str] = Field(default_factory=list, max_length=20)
    unverified_conditions: list[str] = Field(default_factory=list, max_length=20)
    rank_score: ConfidenceBps = 0
    score_kind: Literal["rank_score", "calibrated_probability"] = "rank_score"
    calibration_version: str | None = Field(default=None, max_length=80)
    next_test_ids: list[str] = Field(default_factory=list, max_length=10)


class KnowledgeResult(Strict):
    agent_role: Literal["knowledge"] = "knowledge"
    status: Literal["supported", "no_answer", "conflict", "error"]
    retrieval_status: Literal["answerable", "no_answer", "conflict"] = "no_answer"
    found: bool = False
    product: str
    sources: list[dict] = Field(default_factory=list)
    resources: list[dict] = Field(default_factory=list)
    sop_id: str | None = None
    step_index: int | None = None
    source_ids: list[str] = Field(default_factory=list)
    hypotheses: list[DiagnosticHypothesis] = Field(default_factory=list, max_length=8)
    retrieval_mode: str = Field(default="", max_length=120)
    vector_kind: str = Field(default="", max_length=120)
    index_version: str = Field(default="", max_length=120)
    manifest_sha256: str = Field(default="", max_length=64)
    index_released: bool = False
    support_threshold_bps: ConfidenceBps = 0
    candidate_count: int = Field(default=0, ge=0)
    rejected_unsupported: int = Field(default=0, ge=0)
    conflict_groups: list[dict] = Field(default_factory=list, max_length=20)

    @model_validator(mode="before")
    @classmethod
    def populate_legacy_found(cls, data):
        if not isinstance(data, dict):
            return data
        if "found" not in data:
            data = {
                **data,
                "found": bool(data.get("sources") or data.get("resources") or data.get("sop_id")),
            }
        if "retrieval_status" not in data:
            data = {
                **data,
                "retrieval_status": {
                    "supported": "answerable",
                    "conflict": "conflict",
                }.get(data.get("status"), "no_answer"),
            }
        return data

    @model_validator(mode="after")
    def validate_found_status(self):
        if self.status == "supported" and not self.found:
            raise ValueError("supported knowledge result must be found")
        if self.status == "no_answer" and self.found:
            raise ValueError("no_answer knowledge result cannot be found")
        if self.retrieval_status == "answerable" and (self.status != "supported" or not self.found):
            raise ValueError("answerable knowledge result must be supported and found")
        if self.retrieval_status == "no_answer" and self.status not in {
            "no_answer",
            "error",
        }:
            raise ValueError("no_answer retrieval status requires no_answer or error")
        if self.retrieval_status == "conflict" and (
            self.status != "conflict" or not self.found or not self.conflict_groups
        ):
            raise ValueError("conflict knowledge result requires retained conflict sources")
        return self


class WarrantyDecision(Strict):
    status: Literal["valid", "expired", "unknown"]
    reason_codes: list[str]
    evaluated_on: str
    purchase_date: str | None = None
    warranty_end_date: str | None = None
    policy_source_id: str | None = None
    evidence_refs: list[str] = Field(default_factory=list)


class RuleDecision(Strict):
    agent_role: Literal["rule"] = "rule"
    status: Literal["eligible", "blocked", "needs_input", "manual_review"]
    action: Literal["none", "repair", "replenishment", "replacement", "refund"]
    reason_codes: list[str]
    missing_fields: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    policy_version: str = "competition-after-sales.v1"
    rule_package_id: str | None = None
    warranty: WarrantyDecision | None = None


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


class ClarificationOption(Strict):
    value: str = Field(min_length=1, max_length=120)
    label: str = Field(min_length=1, max_length=200)


class QuestionCandidate(Strict):
    question_id: str = Field(min_length=8, max_length=80)
    field: str = Field(min_length=1, max_length=80)
    source_kind: Literal[
        "task_dependency",
        "product_resolution",
        "diagnostic_hypothesis",
        "sop_observation",
        "evidence_conflict",
        "visual_quality",
        "model_gap",
    ]
    target_task_ids: list[str] = Field(default_factory=list, max_length=20)
    target_hypothesis_ids: list[str] = Field(default_factory=list, max_length=20)
    expected_effect: Literal[
        "unblock_task",
        "resolve_conflict",
        "separate_hypotheses",
        "select_sop_branch",
        "improve_evidence",
    ]
    answerability: Literal["choice", "free_text", "upload", "tool_result"]
    user_burden: int = Field(ge=0, le=5)
    repeat_penalty: int = Field(default=0, ge=0)
    is_required: bool = False
    risk_level: Literal["normal", "high", "critical"] = "normal"
    question: str | None = Field(default=None, min_length=2, max_length=300)
    options: list[ClarificationOption] = Field(default_factory=list, max_length=8)
    score: int = 0
    score_breakdown: dict[str, int] = Field(default_factory=dict)


class ClarificationRequest(Strict):
    """Model-driven minimal clarification (clarify.v1): one question per turn.

    field is intentionally limited to free-text completion fields only.
    Product/order/dealer fields stay on the deterministic question() paths.
    """

    schema_version: Literal["clarify.v1"] = "clarify.v1"
    needs_clarification: bool = False
    field: Literal["symptom", "error_code", "part", "other"] | None = None
    question: str | None = Field(default=None, min_length=2, max_length=300)
    options: list[ClarificationOption] = Field(default_factory=list, max_length=8)
    reason: str | None = Field(default=None, max_length=200)


class QAAcceptance(Strict):
    matches: bool
    confidence_bps: ConfidenceBps
    answer: str = Field(min_length=1, max_length=4000)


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
    response_language: str = Field(default="zh-CN", min_length=2, max_length=35)
    emotion_tone: EmotionTier = "neutral"
    emotion_strategy: EmotionStrategyCode = "standard"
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
        "product_category",
        "order_ref",
        "line_id",
        "received",
        "country",
        "seller",
        "purchase_date",
        "sn",
        "address",
        "purchase_proof",
        "fault_evidence",
        "symptom",
        "error_code",
        "part",
        "other",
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


class DealerIntakeInput(Strict):
    expected_version: int = Field(ge=1)
    card_id: str = Field(min_length=1, max_length=36)
    country: str = Field(min_length=2, max_length=20)
    seller_name: str = Field(min_length=1, max_length=200)
    purchase_date: str = Field(
        min_length=10,
        max_length=10,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    )
    proof_id: str = Field(min_length=1, max_length=36)
    remember_region: bool = False
    remember_product: bool = False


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


class SandboxCaseTransition(Strict):
    expected_version: int = Field(ge=1)
    case_id: str
    case_version: int = Field(ge=1)
    transition: Literal["start_fulfillment", "complete", "reject"]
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
        Literal["none", "repair", "replenishment", "replacement", "refund"],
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
    dealer_authorization: Literal["directory", "authorized", "unauthorized"] = "directory"
    verification_note: str = Field(min_length=5, max_length=1000)


class PurchaseReviewDecision(Strict):
    expected_version: int = Field(ge=1)
    proof_id: str
    action: Literal["reject", "request_material"]
    note: str = Field(min_length=5, max_length=1000)


class SatisfactionInput(Strict):
    expected_version: int = Field(ge=1)
    invitation_id: str = Field(min_length=1, max_length=36)
    score: int = Field(ge=1, le=5)
    nps_score: Literal["promoter", "passive", "detractor"] = "passive"


class TicketDepositInput(Strict):
    """工单沉淀 run 提交体：调用方补充事实（如已确认 PN），值为字符串，多值用换行分隔。"""

    supplements: dict[str, str] = Field(default_factory=dict)
