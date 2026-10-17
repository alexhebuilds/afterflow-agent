"""Durable aggregates. All service mutations lock their session row."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from app.agent.statuses import (
    APPROVAL_STATUSES,
    AUTOMATION_OUTCOMES,
    CASE_STATUSES,
    CONVERSATION_STATUSES,
    HANDOFF_STATUSES,
    OPERATION_STATUSES,
    SERVICE_STATUSES,
    TASK_STATUSES,
)
from app.config import get_settings


def now() -> datetime:
    return datetime.now(UTC)


def uid() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


def status_check(column: str, values: tuple[str, ...], name: str) -> CheckConstraint:
    allowed = ", ".join(f"'{value}'" for value in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=name)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    password: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(20), default="buyer")


class Login(Base):
    __tablename__ = "logins"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner: Mapped[str] = mapped_column(String(36), index=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    claim_owner: Mapped[str | None] = mapped_column(String(36))
    csrf: Mapped[str] = mapped_column(String(64))
    expires: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Service(Base):
    __tablename__ = "sessions"
    __table_args__ = (
        status_check("status", SERVICE_STATUSES, "ck_sessions_status"),
        CheckConstraint(
            "automation_outcome IS NULL OR automation_outcome IN "
            f"({', '.join(repr(value) for value in AUTOMATION_OUTCOMES)})",
            name="ck_sessions_automation_outcome",
        ),
        status_check("handoff_status", HANDOFF_STATUSES, "ck_sessions_handoff_status"),
        status_check(
            "conversation_status",
            CONVERSATION_STATUSES,
            "ck_sessions_conversation_status",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    service_ref: Mapped[str] = mapped_column(String(36), unique=True, default=uid)
    owner: Mapped[str] = mapped_column(String(36), index=True)
    title: Mapped[str] = mapped_column(String(120))
    product: Mapped[str] = mapped_column(String(80), default="待识别产品")
    status: Mapped[str] = mapped_column(String(30), default="open")
    next_action: Mapped[str] = mapped_column(Text, default="补充问题描述，或查看相关资料")
    version: Mapped[int] = mapped_column(Integer, default=1)
    controller_epoch: Mapped[int] = mapped_column(Integer, default=0)
    assignee: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handoff: Mapped[bool] = mapped_column(default=False)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    agent_state: Mapped[dict] = mapped_column(JSON, default=dict)
    evidence_version: Mapped[int] = mapped_column(Integer, default=0)
    automation_outcome: Mapped[str | None] = mapped_column(String(30))
    handoff_status: Mapped[str] = mapped_column(String(30), default="none")
    conversation_status: Mapped[str] = mapped_column(String(30), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    citations: Mapped[list] = mapped_column(JSON, default=list)
    attachment_refs: Mapped[list] = mapped_column(JSON, default=list)
    input_context: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Job(Base):
    __tablename__ = "model_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"), unique=True)
    controller_epoch: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(30), default="pending")
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    use_images: Mapped[bool] = mapped_column(default=False)
    run_version: Mapped[int] = mapped_column(Integer, default=1)
    cancel_version: Mapped[int] = mapped_column(Integer, default=0)
    public_stage: Mapped[str] = mapped_column(String(40), default="accepted")
    current_attempt_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Task(Base):
    __tablename__ = "service_tasks"
    __table_args__ = (
        status_check("status", TASK_STATUSES, "ck_service_tasks_status"),
        UniqueConstraint(
            "session_id",
            "request_item_id",
            name="uq_service_task_request_item",
        ),
        Index(
            "ix_service_tasks_session_status_plan",
            "session_id",
            "status",
            "plan_version",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(120))
    detail: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    resolution: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    origin: Mapped[str] = mapped_column(String(20), default="staff")
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    request_item_id: Mapped[str | None] = mapped_column(String(64))
    identity_status: Mapped[str] = mapped_column(String(30), default="legacy_unresolved")
    product_id: Mapped[str | None] = mapped_column(String(160))
    order_ref: Mapped[str | None] = mapped_column(String(120))
    order_line_id: Mapped[str | None] = mapped_column(String(120))
    source_message_id: Mapped[str | None] = mapped_column(ForeignKey("messages.id"))
    plan_version: Mapped[int] = mapped_column(Integer, default=1)
    mutex_group: Mapped[str | None] = mapped_column(String(80))
    outcome_code: Mapped[str | None] = mapped_column(String(80))
    evidence_version: Mapped[int] = mapped_column(Integer, default=0)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalidated_reason: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TaskDependency(Base):
    __tablename__ = "task_dependencies"
    __table_args__ = (
        UniqueConstraint(
            "task_id",
            "depends_on_task_id",
            name="uq_task_dependency_edge",
        ),
        CheckConstraint("task_id <> depends_on_task_id", name="ck_task_dependency_not_self"),
        Index("ix_task_dependencies_session_task", "session_id", "task_id"),
        Index(
            "ix_task_dependencies_session_predecessor",
            "session_id",
            "depends_on_task_id",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"))
    task_id: Mapped[str] = mapped_column(ForeignKey("service_tasks.id", ondelete="CASCADE"))
    depends_on_task_id: Mapped[str] = mapped_column(
        ForeignKey("service_tasks.id", ondelete="RESTRICT")
    )
    dependency_type: Mapped[str] = mapped_column(String(30), default="hard")
    required_outcomes: Mapped[list] = mapped_column(JSON, default=lambda: ["completed"])
    created_plan_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class HandoffPackage(Base):
    __tablename__ = "handoff_packages"
    __table_args__ = (
        UniqueConstraint("session_id", "version", name="uq_handoff_package_session_version"),
        CheckConstraint("version > 0", name="ck_handoff_package_version_positive"),
        CheckConstraint("priority >= 0", name="ck_handoff_package_priority_nonnegative"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    reason_code: Mapped[str] = mapped_column(String(60))
    reason: Mapped[str] = mapped_column(Text)
    priority: Mapped[int] = mapped_column(Integer, default=20)
    facts_confirmed: Mapped[list] = mapped_column(JSON, default=list)
    facts_inferred: Mapped[list] = mapped_column(JSON, default=list)
    facts_missing: Mapped[list] = mapped_column(JSON, default=list)
    facts_conflicting: Mapped[list] = mapped_column(JSON, default=list)
    attachment_refs: Mapped[list] = mapped_column(JSON, default=list)
    completed_steps: Mapped[list] = mapped_column(JSON, default=list)
    diagnostic_hypotheses: Mapped[list] = mapped_column(JSON, default=list)
    pending_tasks: Mapped[list] = mapped_column(JSON, default=list)
    business_states: Mapped[list] = mapped_column(JSON, default=list)
    failed_delegations: Mapped[list] = mapped_column(JSON, default=list)
    recommended_next_actions: Mapped[list] = mapped_column(JSON, default=list)
    evidence_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class StaffWorkItem(Base):
    __tablename__ = "staff_work_items"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'active', 'resolved', 'cancelled')",
            name="ck_staff_work_item_status",
        ),
        CheckConstraint("priority >= 0", name="ck_staff_work_item_priority_nonnegative"),
        CheckConstraint("escalation_level >= 0", name="ck_staff_work_item_escalation_nonnegative"),
        CheckConstraint("version > 0", name="ck_staff_work_item_version_positive"),
        Index("ix_staff_work_items_queue_status_priority", "queue_id", "status", "priority"),
        Index("ix_staff_work_items_lease_due", "status", "lease_until"),
        Index("ix_staff_work_items_first_response_due", "status", "first_response_due_at"),
        Index("ix_staff_work_items_resolution_due", "status", "resolution_due_at"),
        Index(
            "uq_staff_work_items_active_session",
            "session_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'active')"),
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    queue_id: Mapped[str] = mapped_column(String(60), default="support")
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    priority: Mapped[int] = mapped_column(Integer, default=20)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_response_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolution_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    first_responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    escalation_level: Mapped[int] = mapped_column(Integer, default=0)
    handoff_package_id: Mapped[str] = mapped_column(ForeignKey("handoff_packages.id"))
    resolution_code: Mapped[str | None] = mapped_column(String(60))
    resolution_summary: Mapped[str] = mapped_column(Text, default="")
    resolution_evidence_refs: Mapped[list] = mapped_column(JSON, default=list)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class InternalDraft(Base):
    __tablename__ = "internal_drafts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'sent', 'superseded')",
            name="ck_internal_draft_status",
        ),
        CheckConstraint("version > 0", name="ck_internal_draft_version_positive"),
        Index("ix_internal_drafts_work_item_status", "work_item_id", "status"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    work_item_id: Mapped[str] = mapped_column(ForeignKey("staff_work_items.id"))
    handoff_package_id: Mapped[str] = mapped_column(ForeignKey("handoff_packages.id"))
    evidence_version: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    created_by: Mapped[str] = mapped_column(String(60))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Attachment(Base):
    __tablename__ = "attachments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    name: Mapped[str] = mapped_column(String(180))
    mime: Mapped[str] = mapped_column(String(60))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    kind: Mapped[str] = mapped_column(String(60))
    actor: Mapped[str] = mapped_column(String(36))
    detail: Mapped[str] = mapped_column(Text, default="")
    private: Mapped[bool] = mapped_column(default=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Command(Base):
    __tablename__ = "commands"
    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    service_ref: Mapped[str] = mapped_column(String(36))


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(30))
    source_layer: Mapped[str] = mapped_column(String(30), default="legacy", index=True)
    source_record_id: Mapped[str | None] = mapped_column(String(80), index=True)
    language: Mapped[str] = mapped_column(String(40), default="")
    sha256: Mapped[str] = mapped_column(String(64), default="")
    content_sha256: Mapped[str] = mapped_column(String(64), default="", index=True)
    knowledge_type: Mapped[str | None] = mapped_column(String(40), index=True)
    product_ids: Mapped[list] = mapped_column(JSON, default=list)
    product_numbers: Mapped[list] = mapped_column(JSON, default=list)
    product_category: Mapped[str | None] = mapped_column(String(20), index=True)
    visibility: Mapped[str] = mapped_column(String(30), default="public")
    source_row: Mapped[int | None] = mapped_column(Integer)
    source_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dataset_sha256: Mapped[str] = mapped_column(String(64), default="")


class Chunk(Base):
    __tablename__ = "chunks"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    page: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)


class QueryExample(Base):
    __tablename__ = "query_examples"
    __table_args__ = (
        CheckConstraint(
            "route_hint IN ('usage', 'troubleshoot', 'other')",
            name="ck_query_examples_route_hint",
        ),
        CheckConstraint(
            "visibility = 'public'",
            name="ck_query_examples_public",
        ),
        CheckConstraint(
            "usage_scope = 'understanding_support'",
            name="ck_query_examples_usage_scope",
        ),
        Index(
            "ix_query_examples_dataset_active_route",
            "dataset_sha256",
            "active",
            "route_hint",
        ),
    )

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    source_knowledge_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id"),
        unique=True,
    )
    query_text: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(String(40))
    route_hint: Mapped[str] = mapped_column(String(20))
    hint_method: Mapped[str] = mapped_column(String(40))
    hint_version: Mapped[str] = mapped_column(String(80))
    visibility: Mapped[str] = mapped_column(String(30), default="public")
    source_sha256: Mapped[str] = mapped_column(String(64))
    dataset_sha256: Mapped[str] = mapped_column(String(64))
    query_index_version: Mapped[str] = mapped_column(String(100))
    usage_scope: Mapped[str] = mapped_column(String(40))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    source_row: Mapped[int] = mapped_column(Integer)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class QueryExampleProduct(Base):
    __tablename__ = "query_example_products"

    query_example_id: Mapped[str] = mapped_column(
        ForeignKey("query_examples.id", ondelete="CASCADE"),
        primary_key=True,
    )
    product_number: Mapped[str] = mapped_column(
        String(80),
        primary_key=True,
        index=True,
    )


class Knowledge(Base):
    __tablename__ = "knowledge"
    __table_args__ = (
        CheckConstraint(
            "state IN ('draft', 'submitted', 'review', 'checked', 'published', "
            "'rejected', 'rolled_back')",
            name="ck_knowledge_state",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    title: Mapped[str] = mapped_column(String(160))
    answer: Mapped[str] = mapped_column(Text)
    source_ids: Mapped[list] = mapped_column(JSON)
    conditions: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(30), default="draft")
    version: Mapped[int] = mapped_column(Integer, default=1)
    checks: Mapped[dict] = mapped_column(JSON, default=dict)
    history: Mapped[list] = mapped_column(JSON, default=list)
    source_session_id: Mapped[str | None] = mapped_column(ForeignKey("sessions.id"), index=True)
    source_work_item_id: Mapped[str | None] = mapped_column(
        ForeignKey("staff_work_items.id"), index=True
    )
    resolution_code: Mapped[str | None] = mapped_column(String(60))
    permission_class: Mapped[str] = mapped_column(String(30), default="internal_candidate")
    rights: Mapped[dict] = mapped_column(JSON, default=dict)
    redaction: Mapped[dict] = mapped_column(JSON, default=dict)
    evaluation: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    submitted_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    evaluated_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    published_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    publication_version: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KnowledgeIndexManifest(Base):
    __tablename__ = "knowledge_index_manifests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    index_version: Mapped[str] = mapped_column(String(120), unique=True)
    document_ids: Mapped[list] = mapped_column(JSON, default=list)
    knowledge_ids: Mapped[list] = mapped_column(JSON, default=list)
    sop_ids: Mapped[list] = mapped_column(JSON, default=list)
    source_hashes: Mapped[dict] = mapped_column(JSON, default=dict)
    build_config: Mapped[dict] = mapped_column(JSON, default=dict)
    evaluation_report_id: Mapped[str | None] = mapped_column(String(120))
    manifest_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KnowledgeIndexPointer(Base):
    __tablename__ = "knowledge_index_pointers"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    manifest_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_index_manifests.id"),
    )
    previous_manifest_id: Mapped[str | None] = mapped_column(
        ForeignKey("knowledge_index_manifests.id"),
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    switched_by: Mapped[str] = mapped_column(String(80))
    switched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KnowledgePublication(Base):
    __tablename__ = "knowledge_publications"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'rolled_back')",
            name="ck_knowledge_publication_status",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    version: Mapped[int] = mapped_column(Integer, unique=True)
    manifest_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    knowledge_ids: Mapped[list] = mapped_column(JSON)
    document_ids: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    rolled_back_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    rolled_back_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SandboxOrder(Base):
    __tablename__ = "sandbox_orders"
    order_ref: Mapped[str] = mapped_column(String(64), primary_key=True)
    shipping_address: Mapped[str | None] = mapped_column(Text)
    source_rows: Mapped[list] = mapped_column(JSON, default=list)
    data_classification: Mapped[str] = mapped_column(String(50))
    dataset_sha256: Mapped[str] = mapped_column(String(64), index=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SandboxOrderLine(Base):
    __tablename__ = "sandbox_order_lines"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    order_ref: Mapped[str] = mapped_column(ForeignKey("sandbox_orders.order_ref"), index=True)
    source_row: Mapped[int] = mapped_column(Integer)
    source_number: Mapped[str | None] = mapped_column(String(40))
    sku: Mapped[str | None] = mapped_column(String(80))
    product_description: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[str | None] = mapped_column(String(40))
    purchase_date: Mapped[str | None] = mapped_column(Text)
    warranty_end_date: Mapped[str | None] = mapped_column(Text)
    order_status: Mapped[str | None] = mapped_column(Text)
    carrier: Mapped[str | None] = mapped_column(Text)
    tracking_number: Mapped[str | None] = mapped_column(Text)
    tracking_status: Mapped[str | None] = mapped_column(Text)
    shipped_at: Mapped[str | None] = mapped_column(Text)
    amount: Mapped[str | None] = mapped_column(String(80))


class AuthorizedDealer(Base):
    __tablename__ = "authorized_dealers"
    __table_args__ = (
        UniqueConstraint(
            "country",
            "casefold_name",
            name="uq_authorized_dealers_country_casefold",
        ),
    )

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    country: Mapped[str] = mapped_column(String(20), index=True)
    canonical_name: Mapped[str] = mapped_column(Text)
    casefold_name: Mapped[str] = mapped_column(Text)
    normalized_name: Mapped[str] = mapped_column(Text)
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    source_rows: Mapped[list] = mapped_column(JSON, default=list)
    match_policy: Mapped[str] = mapped_column(String(80))
    dataset_sha256: Mapped[str] = mapped_column(String(64), index=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ErrorCode(Base):
    """RoboVac 错误码精确索引：码 -> 释义 -> 关联知识，供精确匹配而非向量召回。"""

    __tablename__ = "error_codes"

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    code_family: Mapped[str] = mapped_column(String(10))
    meaning: Mapped[str] = mapped_column(Text)
    product_category: Mapped[str] = mapped_column(String(20), default="robovac", index=True)
    product_numbers: Mapped[list] = mapped_column(JSON, default=list)
    knowledge_ids: Mapped[list] = mapped_column(JSON, default=list)
    source_rows: Mapped[list] = mapped_column(JSON, default=list)
    dataset_sha256: Mapped[str] = mapped_column(String(64), index=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CustomerPreference(Base):
    """经授权的买家偏好（语言/地区/最近产品），非画像数据；180 天滑动 TTL，可撤回。"""

    __tablename__ = "customer_preferences"
    __table_args__ = (UniqueConstraint("owner", "key", name="uq_customer_preference_owner_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    owner: Mapped[str] = mapped_column(String(36), index=True)
    key: Mapped[str] = mapped_column(String(30))
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    source_ref: Mapped[str | None] = mapped_column(String(36))
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_access_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Evidence(Base):
    __tablename__ = "service_evidence"
    __table_args__ = (
        UniqueConstraint("session_id", "field", name="uq_service_evidence_field"),
        CheckConstraint(
            "confidence_bps >= 0 AND confidence_bps <= 10000",
            name="ck_service_evidence_confidence_bps",
        ),
        CheckConstraint(
            "status IN ('missing', 'inferred', 'confirmed', 'conflict')",
            name="ck_service_evidence_status",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    field: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20), default="missing")
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    confidence_bps: Mapped[int] = mapped_column(Integer, default=0)
    confidence_method: Mapped[str] = mapped_column(String(40), default="unscored")
    version: Mapped[int] = mapped_column(Integer, default=1)


class RunAttempt(Base):
    __tablename__ = "agent_run_attempts"
    __table_args__ = (UniqueConstraint("run_id", "version", name="uq_run_attempt_version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    run_id: Mapped[str] = mapped_column(ForeignKey("model_jobs.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    counters: Mapped[dict] = mapped_column(JSON, default=dict)
    checkpoint: Mapped[dict] = mapped_column(JSON, default=dict)
    recovery: Mapped[dict] = mapped_column(JSON, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(80))
    manifest: Mapped[dict] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Delegation(Base):
    __tablename__ = "agent_delegations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("agent_run_attempts.id"), index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("service_tasks.id"))
    role: Mapped[str] = mapped_column(String(20))
    input_hash: Mapped[str] = mapped_column(String(64))
    evidence_version: Mapped[int] = mapped_column(Integer)
    controller_epoch: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    contract: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON, default=dict)


class NodeExecution(Base):
    __tablename__ = "agent_node_executions"
    __table_args__ = (
        UniqueConstraint("attempt_id", "sequence", name="uq_node_execution_sequence"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("agent_run_attempts.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    node: Mapped[str] = mapped_column(String(80))
    stage: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(30))
    state_ref: Mapped[dict] = mapped_column(JSON, default=dict)
    state_sha256: Mapped[str] = mapped_column(String(64))
    error_code: Mapped[str | None] = mapped_column(String(80))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ToolRun(Base):
    __tablename__ = "tool_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    attempt_id: Mapped[str | None] = mapped_column(ForeignKey("agent_run_attempts.id"), index=True)
    delegation_id: Mapped[str | None] = mapped_column(
        ForeignKey("agent_delegations.id"), index=True
    )
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    case_id: Mapped[str | None] = mapped_column(String(36), index=True)
    tool_id: Mapped[str] = mapped_column(String(80), index=True)
    status: Mapped[str] = mapped_column(String(30))
    input_hash: Mapped[str] = mapped_column(String(64))
    input_summary: Mapped[dict] = mapped_column(JSON, default=dict)
    output_hash: Mapped[str] = mapped_column(String(64), default="")
    output_payload: Mapped[dict] = mapped_column(JSON, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(80))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class GateDecision(Base):
    __tablename__ = "gate_decisions"
    __table_args__ = (
        CheckConstraint(
            "score_bps >= 0 AND score_bps <= 10000",
            name="ck_gate_decisions_score_bps",
        ),
        CheckConstraint(
            "threshold_bps >= 0 AND threshold_bps <= 10000",
            name="ck_gate_decisions_threshold_bps",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    task_id: Mapped[str | None] = mapped_column(ForeignKey("service_tasks.id"))
    risk: Mapped[str] = mapped_column(String(30))
    score_bps: Mapped[int] = mapped_column(Integer)
    threshold_bps: Mapped[int] = mapped_column(Integer)
    decision: Mapped[str] = mapped_column(String(30))
    reason_codes: Mapped[list] = mapped_column(JSON, default=list)
    evidence_refs: Mapped[list] = mapped_column(JSON, default=list)
    calibration_version: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class RuleRun(Base):
    __tablename__ = "rule_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("service_tasks.id"), index=True)
    rule_package_id: Mapped[str | None] = mapped_column(ForeignKey("rule_packages.id"))
    policy_version: Mapped[str] = mapped_column(String(80))
    input_hash: Mapped[str] = mapped_column(String(64))
    output: Mapped[dict] = mapped_column(JSON)
    output_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class DecisionEvent(Base):
    __tablename__ = "decision_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    attempt_id: Mapped[str | None] = mapped_column(String(36), index=True)
    delegation_id: Mapped[str | None] = mapped_column(String(36))
    event_type: Mapped[str] = mapped_column(String(60), index=True)
    actor: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict] = mapped_column(JSON)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    previous_hash: Mapped[str] = mapped_column(String(64))
    event_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class OrderGrant(Base):
    __tablename__ = "order_access_grants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    owner: Mapped[str] = mapped_column(String(36))
    order_ref: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(40), default="after_sales")
    proof_id: Mapped[str] = mapped_column(ForeignKey("attachments.id"))
    verified_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    expires: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)


class SOP(Base):
    __tablename__ = "published_sops"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    product: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(String(160))
    symptoms: Mapped[list] = mapped_column(JSON)
    steps: Mapped[list] = mapped_column(JSON)
    source_ids: Mapped[list] = mapped_column(JSON)
    source_hashes: Mapped[dict] = mapped_column(JSON)
    countries: Mapped[list] = mapped_column(JSON, default=list)
    channels: Mapped[list] = mapped_column(JSON, default=list)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    state: Mapped[str] = mapped_column(String(20), default="draft")
    published_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RulePackage(Base):
    __tablename__ = "rule_packages"
    __table_args__ = (UniqueConstraint("name", "version", name="uq_rule_package_name_version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(40))
    products: Mapped[list] = mapped_column(JSON, default=list)
    countries: Mapped[list] = mapped_column(JSON, default=list)
    channels: Mapped[list] = mapped_column(JSON, default=list)
    rules: Mapped[dict] = mapped_column(JSON)
    sha256: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(20), default="draft")
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CaseProposal(Base):
    __tablename__ = "case_proposals"
    __table_args__ = (
        status_check(
            "approval_status",
            APPROVAL_STATUSES,
            "ck_case_proposals_approval_status",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("service_tasks.id"))
    action_type: Mapped[str] = mapped_column(String(40))
    snapshot: Mapped[dict] = mapped_column(JSON)
    sha256: Mapped[str] = mapped_column(String(64))
    evidence_version: Mapped[int] = mapped_column(Integer)
    approval_status: Mapped[str] = mapped_column(String(30), default="not_required")
    token_hash: Mapped[str] = mapped_column(String(64))
    expires: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed: Mapped[bool] = mapped_column(default=False)
    invalidated: Mapped[bool] = mapped_column(default=False)


class ServiceCase(Base):
    __tablename__ = "service_cases"
    __table_args__ = (
        status_check("status", CASE_STATUSES, "ck_service_cases_status"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    proposal_id: Mapped[str] = mapped_column(ForeignKey("case_proposals.id"), unique=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("service_tasks.id"))
    case_ref: Mapped[str] = mapped_column(String(60), unique=True)
    entitlement_key: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(30), default="recorded")
    integration_mode: Mapped[str] = mapped_column(String(20), default="assisted")
    snapshot: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)
    reviewer: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CaseOperation(Base):
    __tablename__ = "case_operations"
    __table_args__ = (
        status_check("status", OPERATION_STATUSES, "ck_case_operations_status"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    case_id: Mapped[str] = mapped_column(ForeignKey("service_cases.id"), unique=True)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    confirmation: Mapped[dict] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer, default=1)
    idempotency_key: Mapped[str | None] = mapped_column(String(160), unique=True)
    external_ref: Mapped[str | None] = mapped_column(String(120), index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    next_reconcile_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_error: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'delivered', 'unknown', 'failed', 'cancelled')",
            name="ck_outbox_event_status",
        ),
        Index("ix_outbox_events_dispatch", "status", "next_attempt_at"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    case_id: Mapped[str | None] = mapped_column(ForeignKey("service_cases.id"), index=True)
    operation_id: Mapped[str | None] = mapped_column(ForeignKey("case_operations.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict] = mapped_column(JSON)
    dedupe_key: Mapped[str] = mapped_column(String(160), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class InboxReceipt(Base):
    __tablename__ = "inbox_receipts"
    __table_args__ = (
        UniqueConstraint("provider", "event_id", name="uq_inbox_receipt_provider_event"),
        CheckConstraint(
            "status IN ('received', 'processed', 'ignored', 'rejected')",
            name="ck_inbox_receipt_status",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    provider: Mapped[str] = mapped_column(String(60))
    event_id: Mapped[str] = mapped_column(String(120))
    body_sha256: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON)
    signature_valid: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(20), default="received")
    error: Mapped[str | None] = mapped_column(String(100))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


engine = create_engine(
    get_settings().database_url,
    pool_pre_ping=True,
    connect_args={"options": "-c timezone=UTC"},
)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def get_db():
    with SessionLocal() as db:
        yield db
