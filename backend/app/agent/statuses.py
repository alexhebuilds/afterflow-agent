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
]
AUTOMATION_OUTCOMES = (
    "resolved",
    "case_submitted",
    "seller_referred",
    "escalated",
)

HandoffStatus = Literal[
    "none",
    "requested",
    "queued",
    "accepted",
    "released",
    "cancelled",
]
HANDOFF_STATUSES = (
    "none",
    "requested",
    "queued",
    "accepted",
    "released",
    "cancelled",
)
HANDOFF_TERMINAL = frozenset({"none", "released", "cancelled"})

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
    "pending",
    "running",
    "succeeded",
    "failed",
    "unknown",
    "compensating",
    "compensated",
    "manual_review",
]
OPERATION_STATUSES = (
    "pending",
    "running",
    "succeeded",
    "failed",
    "unknown",
    "compensating",
    "compensated",
    "manual_review",
)
OPERATION_UNRESOLVED = frozenset({"pending", "running", "unknown", "compensating"})
