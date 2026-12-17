"""Registered tools and role permissions for Agent execution."""

from dataclasses import dataclass, replace
from typing import Literal

RiskLevel = Literal["read", "decision", "side_effect"]


@dataclass(frozen=True)
class ToolDefinition:
    tool_id: str
    description: str
    risk: RiskLevel
    roles: tuple[str, ...]
    timeout_seconds: int = 10
    transport: Literal["local", "mcp"] = "local"


TOOL_REGISTRY: dict[str, ToolDefinition] = {
    "lookup_order": ToolDefinition("lookup_order", "Query order and line information", "read", ("order",)),
    "lookup_logistics": ToolDefinition("lookup_logistics", "Query delivery status", "read", ("order",)),
    "retrieve_knowledge": ToolDefinition("retrieve_knowledge", "Retrieve published troubleshooting knowledge", "read", ("knowledge",)),
    "evaluate_case_eligibility": ToolDefinition("evaluate_case_eligibility", "Evaluate after-sales eligibility", "decision", ("rule",)),
    "check_warranty": ToolDefinition("check_warranty", "Check warranty evidence", "decision", ("rule",)),
    "validate_dealer": ToolDefinition("validate_dealer", "Validate dealer evidence", "decision", ("rule",)),
}


def tools_for_role(role: str) -> tuple[str, ...]:
    return tuple(item.tool_id for item in TOOL_REGISTRY.values() if role in item.roles)


def get_tool(tool_id: str) -> ToolDefinition:
    try:
        definition = TOOL_REGISTRY[tool_id]
    except KeyError as exc:
        raise ValueError(f"UNKNOWN_TOOL:{tool_id}") from exc
    from app.config import get_settings

    remote_tools = {
        item.strip() for item in get_settings().mcp_tool_ids.split(",") if item.strip()
    }
    if tool_id in remote_tools:
        return replace(definition, transport="mcp")
    return definition


def is_allowed(role: str, tool_id: str) -> bool:
    return tool_id in tools_for_role(role)
