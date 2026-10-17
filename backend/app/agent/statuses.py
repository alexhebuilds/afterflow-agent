"""Canonical domain statuses shared by persistence and API contracts."""

from typing import Literal

TaskStatus = Literal[
    "pending",
    "blocked",
    "in_progress",
    "completed",
    "rejected",
    "cancelled",
]
TASK_STATUSES = (
    "pending",
    "blocked",
    "in_progress",
    "completed",
    "rejected",
    "cancelled",
)
TASK_TERMINAL = frozenset({"completed", "rejected", "cancelled"})
TaskPhase = Literal[
    "awaiting_confirmation",
    "troubleshooting",
    "waiting_external",
    "completed",
    "rejected",
    "cancelled",
]

AutomationOutcome = Literal[
    "resolved",
    "case_submitted",
    "seller_referred",
    "escalated",
    "externally_verified",
    "externally_rejected",
    "externally_accepted",
]
AUTOMATION_OUTCOMES = (
    "resolved",
    "case_submitted",
    "seller_referred",
    "escalated",
    "externally_verified",
    "externally_rejected",
    "externally_accepted",
)

HandoffStatus = Literal[
    "none",
    "requested",
    "queued",
    "accepted",
    "released",
    "cancelled",
    "completed",
]
HANDOFF_STATUSES = (
    "none",
    "requested",
    "queued",
    "accepted",
    "released",
    "cancelled",
    "completed",
)
HANDOFF_TERMINAL = frozenset({"none", "released", "cancelled", "completed"})

ConversationStatus = Literal[
    "open",
    "waiting_user",
    "waiting_human",
    "waiting_external",
    "closed",
]
CONVERSATION_STATUSES = (
    "open",
    "waiting_user",
    "waiting_human",
    "waiting_external",
    "closed",
)

# Legacy service.status remains a reducer projection until the four axes fully replace it.
ServiceStatus = Literal[
    "open",
    "waiting_user",
    "waiting_human",
    "waiting_external",
    "in_progress",
    "closed",
]
SERVICE_STATUSES = (
    "open",
    "waiting_user",
    "waiting_human",
    "waiting_external",
    "in_progress",
    "closed",
)

CaseStatus = Literal[
    "draft",
    "awaiting_approval",
    "awaiting_user_confirmation",
    "recorded",
    "human_reviewing",
    "submitting",
    "accepted",
    "in_progress",
    "completed",
    "rejected",
    "cancelled",
    "manual_review",
    "unknown",
]
CASE_STATUSES = (
    "draft",
    "awaiting_approval",
    "awaiting_user_confirmation",
    "recorded",
    "human_reviewing",
    "submitting",
    "accepted",
    "in_progress",
    "completed",
    "rejected",
    "cancelled",
    "manual_review",
    "unknown",
)
CASE_TERMINAL = frozenset({"completed", "rejected", "cancelled"})

ApprovalStatus = Literal[
    "not_required",
    "pending",
    "approved",
    "rejected",
    "expired",
]
APPROVAL_STATUSES = (
    "not_required",
    "pending",
    "approved",
    "rejected",
    "expired",
)

OperationStatus = Literal[
    "recorded",
    "pending",
    "processing",
    "accepted",
    "in_progress",
    "completed",
    "rejected",
    "cancelled",
    "running",
    "succeeded",
    "failed",
    "unknown",
    "compensating",
    "compensated",
    "manual_review",
]
OPERATION_STATUSES = (
    "recorded",
    "pending",
    "processing",
    "accepted",
    "in_progress",
    "completed",
    "rejected",
    "cancelled",
    "running",
    "succeeded",
    "failed",
    "unknown",
    "compensating",
    "compensated",
    "manual_review",
)
OPERATION_UNRESOLVED = frozenset(
    {"pending", "processing", "running", "unknown", "compensating"}
)
