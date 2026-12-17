from types import SimpleNamespace as Record

from app.agent.graph import local_understanding
from app.agent.orchestration import IntentCheck, execution_board, route_turn
from app.agent.task_graph import refresh_task_schedule
from app.db import Service, SessionLocal, Task


def route(text, **overrides):
    options = dict(
        enabled=True,
        ambiguous=False,
        has_media=False,
        has_context=False,
        compact=False,
        classifier="fast",
    )
    return route_turn(local_understanding(text), **{**options, **overrides})


def test_classification_scope():
    question = "扫地机器人 S1 Pro 回不了基站"
    assert route(question) == "classify"
    assert route(question, classifier="") == "full"
    assert route(question, has_context=True) == "full"
    assert route(question, has_media=True) == "full"
    assert route(question + "，我还想退款") == "full"


def test_local_and_media():
    assert route("你好") == "local"
    assert route("扫地机器人冒烟") == "local"
    assert route("发张图片", has_media=True, compact=True) == "material"


def test_classifier_requires_agreement():
    check = IntentCheck(intent="usage", confidence_bps=9000, single_read_only_request=True)
    assert check.accepts("usage")
    assert not check.accepts("troubleshoot")
    check.confidence_bps = 8999
    assert not check.accepts("usage")
    check.confidence_bps = 9999
    check.single_read_only_request = False
    assert not check.accepts("usage")


def task(key, kind="usage", priority=50, status="in_progress", order=None):
    return Record(
        id=key,
        kind=kind,
        status=status,
        invalidated_at=None,
        order_ref=order,
        version=3,
        state={"priority": priority},
        source_message_id="old",
    )


def plan(tasks, authorized=True, status="confirmed"):
    return execution_board(
        tasks,
        {"product": Record(id="e", status=status, value="private")},
        version=4,
        message_id="current",
        order_ref="A",
        authorized=authorized,
    )


def test_priority_and_blocking():
    blocked = task("blocked", priority=100, status="blocked")
    chosen = task("chosen", priority=90)
    board = plan([blocked, task("later"), chosen])
    assert board["steps"]["knowledge"] == {"task_id": "chosen", "version": 3}
    assert board["deferred"] == {"blocked": "NOT_READY", "later": "ROLE_BUSY"}
    assert "private" not in str(board)
    assert not plan([chosen], status="conflict")["steps"]


def test_order_scope_and_rule_dependency():
    tasks = [task("other", "policy", 99, order="B"), task("ok", "after_sales", order="A")]
    board = plan(tasks)
    assert board["steps"]["order"] == board["steps"]["rule"]
    assert board["steps"]["order"]["task_id"] == "ok"
    assert "order" not in plan(tasks, authorized=False)["steps"]
    tasks[1].state["requires_reconciliation"] = True
    assert not plan(tasks)["steps"]


def test_new_evidence_releases_missing_input_only():
    with SessionLocal.begin() as db:
        service = Service(owner="test", title="test")
        db.add(service)
        db.flush()
        item = Task(
            session_id=service.id,
            origin="agent",
            kind="usage",
            title="test",
            detail="test",
            status="pending",
            state={"missing_fields": ["product"]},
        )
        db.add(item)
        db.flush()
        refresh_task_schedule(db, service.id)
        assert item.status == "blocked"
        refresh_task_schedule(db, service.id, confirmed={"product"})
        assert item.status == "in_progress"
        refresh_task_schedule(db, service.id, confirmed=set())
        assert item.status == "blocked"


def test_policy_preflight_never_grants_order_access():
    policy = task("p", "policy", status="blocked")
    policy.state["blocked_reason"] = "MISSING_REQUIRED_INPUT"
    options = dict(version=2, message_id="current", order_ref=None, authorized=False)
    facts = {"product": Record(id="e", status="confirmed")}
    board = execution_board([policy], facts, **options)
    assert board["steps"] == {"rule": {"task_id": "p", "version": 3, "preflight": True}}
    assert policy.status == "blocked"
    policy.state["blocked_reason"] = "DEPENDENCY_NOT_READY"
    assert not execution_board([policy], facts, **options)["steps"]


def test_tool_registry_keeps_role_permissions_explicit():
    from app.agent.tool_registry import get_tool, is_allowed, tools_for_role

    assert tools_for_role("order") == ("lookup_order", "lookup_logistics")
    assert is_allowed("knowledge", "retrieve_knowledge")
    assert not is_allowed("knowledge", "lookup_order")
    assert get_tool("evaluate_case_eligibility").risk == "decision"


def test_mcp_gateway_builds_tools_call_request():
    from app.agent.mcp_gateway import MCPRemoteClient
    from app.agent.tool_registry import get_tool

    client = MCPRemoteClient("http://mcp.test/tools")
    definition = get_tool("lookup_order")
    assert client.endpoint.endswith("/tools")
    assert definition.transport == "local"


def test_skill_loader_matches_task_keywords():
    from app.agent.skill_loader import discover_skills, match_skills

    skills = discover_skills("skills")
    assert {skill.name for skill in skills} == {"charging-failure", "warranty-check"}
    assert match_skills("skills", "troubleshoot", "设备充不上电")[0].name == "charging-failure"
    assert match_skills("skills", "policy", "查保修")[0].name == "warranty-check"


def test_skill_instructions_are_part_of_expert_input_contract():
    from app.agent.schemas import KnowledgeInput

    item = KnowledgeInput(product="T2080", query="充不上电", skill_instructions=["检查电源和触点"])
    assert item.skill_instructions == ["检查电源和触点"]


def test_skill_refs_are_versioned_in_expert_input():
    from app.agent.schemas import KnowledgeInput

    item = KnowledgeInput(product="T2080", query="充不上电", skill_refs=["charging-failure@1.0.0"])
    assert item.skill_refs == ["charging-failure@1.0.0"]


def test_mcp_tool_selection_can_be_configured(monkeypatch):
    from app.agent.tool_registry import get_tool
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "mcp_tool_ids", "lookup_order")
    assert get_tool("lookup_order").transport == "mcp"
    assert get_tool("lookup_logistics").transport == "local"


def test_observability_redacts_sensitive_fields():
    from app.agent.observability import redact

    value = redact({"order_ref": "ORDER-123", "role": "order", "nested": {"token": "secret"}})
    assert value == {"order_ref": "[REDACTED]", "role": "order", "nested": {"token": "[REDACTED]"}}
