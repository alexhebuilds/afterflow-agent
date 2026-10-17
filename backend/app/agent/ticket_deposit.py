"""工单沉淀子图：把人工客服已解决的非权限类对话抽取为可检索工单知识。

独立 LangGraph 子图（collect → screen → redact → extract → review → persist），
不接入主图 understand/dispatch/reduce/respond 流程；由其他节点在人工办结后
程序化调用（是否发起沉淀、何时沉淀由调用方决定），
向上只暴露 run_ticket_deposit / ticket_deposit_status / revoke_ticket_deposit。

治理边界（对齐《三项核心能力-具体处理方案》§3.3 与向量库三集合架构）：
- 只沉淀非权限类问题（troubleshoot/usage）；退款、换货、补发、质保资格等
  权限类内容由 screen 节点排除，绝不进入知识库。
- 对话中的多个独立问题、多套 SOP 按条拆分：每个独立问题沉淀为一张单独的
  工单文档（Document/Chunk），互不合并。必填（产品 PN、故障现象、解决步骤）
  缺失的子工单跳过并在结果中返回原因，不阻塞其他子工单；调用方可携带
  supplements（如已确认的产品 PN）重试补齐。
- 抽取前对对话记录做确定性 PII 脱敏；调用方传入的 supplements 同样过
  脱敏与兜底扫描；只有脱敏后的文本才进入模型。
- 沉淀结果只写 candidate 文档与 draft 知识建议；显式提交、异人审核、离线
  评测与发布完成前不会进入线上检索。重复调用按序幂等覆盖。
- PG Document/Chunk 是唯一事实来源；向量库不可用时沉淀不失败，可由
  vector-sync 全量重建补齐。
"""

import asyncio
import re
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.agent.audit import append_decision_event
from app.agent.domain import facts as service_facts
from app.agent.domain import known_product, sha
from app.agent.domain import value as fact_value
from app.agent.provider import ProviderError, structured
from app.catalog import CatalogUnavailable, find_product
from app.competition import category_from_path
from app.config import get_settings
from app.db import Chunk, Document, Event, Knowledge, Message, Service, SessionLocal, Task, now

TICKET_SCHEMA_VERSION = "agent-ticket.v1"
KNOWLEDGE_SCOPES = {"troubleshoot", "usage"}
PERMISSION_SCOPES = {"after_sales", "policy", "logistics"}
PERMISSION_TOPIC_PATTERNS = {
    "refund": re.compile(r"退款|退货退款|退换|refund", re.I),
    "replacement": re.compile(r"换货|换新|置换|replacement|exchange", re.I),
    "reshipment": re.compile(r"补发|补寄|重发|reship|resend", re.I),
    "warranty_claim": re.compile(r"质保.{0,4}申请|保修.{0,4}(申请|索赔)|warranty claim", re.I),
    "order_authorization": re.compile(r"订单归属|购买凭证核验|order ownership", re.I),
}
KNOWLEDGE_SIGNAL = re.compile(
    r"报错|错误码|故障|不工作|无法|不能|不出水|异响|指示灯|断连|掉线|清扫|固件|升级|"
    r"error|warning|troubleshoot|not working|how to|reset|firmware|sensor|stuck",
    re.I,
)
FAULT_CODE_PATTERN = re.compile(
    r"(?:problem code|probleemcode|error code|错误码|故障码)[:：]?\s*"
    r"([A-Z]{0,2}\d{1,4}[A-Z]?(?:-[A-Za-z][\w\s]{0,24})?)",
    re.I,
)
E_CODE_TOKEN = re.compile(r"\b(?:EB\d{1,2}[A-Z]?|E\d{1,2}[A-Z]?)\b", re.I)
PROBLEM_TYPE_HINTS = {
    "error": re.compile(r"报错|错误|故障|error", re.I),
    "warning": re.compile(r"警告|提醒|warning", re.I),
    "usage": re.compile(r"怎么用|如何|使用方法|说明书|how to|usage|manual", re.I),
}
PII_PATTERNS: dict[str, re.Pattern] = {
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "phone": re.compile(
        r"(?<!\d)(?:\+?\d{1,3}[\s-])?(?:1[3-9]\d{9}|0\d{2,3}[\s-]?\d{7,8}"
        r"|\d{3}[\s-]\d{4}[\s-]\d{4}|\d{3}[\s-]\d{3}[\s-]\d{4})(?!\d)"
    ),
    "id_card": re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),
    "order_ref": re.compile(r"\bAnker\d{2,}\b", re.I),
    "sn": re.compile(r"\bSN[:：#]?\s*[A-Z0-9-]{6,}\b", re.I),
    "tracking": re.compile(
        r"(?:运单号|快递单号|tracking(?:\s*(?:number|no\.?))?[:：]?)\s*([A-Z0-9]{8,})",
        re.I,
    ),
    "url": re.compile(r"https?://\S+|www\.\S+"),
}
REDACTED_MARKER = "[已脱敏:{label}]"

# 调用方可传入的补充事实键；文本值一律先脱敏再入库。
SUPPORT_FIELD_KEYS = {
    "product_pn",
    "product_name",
    "part_name",
    "fault_code",
    "problem_type",
    "symptom_summary",
    "environment",
    "resolution_steps",
    "resolution_outcome",
    "follow_ups",
}
# 子工单级必填：缺任一项则该子工单跳过（不阻塞其他子工单）。
REQUIRED_FIELDS = ("product_pn", "symptom_summary", "resolution_steps")
OUTCOMES = {"resolved", "workaround", "not_resolved", "pending"}
PROBLEM_TYPES = {"error", "warning", "usage", "other"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TicketExtractionItem(Strict):
    """单张工单的抽取合同：一个独立问题/一套 SOP 对应一条。"""

    product_pn: str | None = Field(default=None, max_length=20)
    product_name: str | None = Field(default=None, max_length=80)
    part_name: str | None = Field(default=None, max_length=80)
    fault_code: str | None = Field(default=None, max_length=120)
    problem_type: Literal["error", "warning", "usage", "other"] | None = None
    symptom_summary: str | None = Field(default=None, max_length=1200)
    environment: str | None = Field(default=None, max_length=400)
    resolution_steps: list[str] = Field(default_factory=list, max_length=12)
    resolution_outcome: Literal["resolved", "workaround", "not_resolved", "pending"] | None = None
    follow_ups: list[str] = Field(default_factory=list, max_length=6)
    locale: Literal["zh-CN", "en"] = "zh-CN"
    excluded_scopes: list[str] = Field(default_factory=list, max_length=6)


class TicketExtractionBatch(Strict):
    """LLM 批量抽取合同：多个独立问题/SOP 必须拆分为多条。"""

    tickets: list[TicketExtractionItem] = Field(min_length=1, max_length=8)


class TicketDepositState(TypedDict, total=False):
    session_id: str
    operator_id: str
    supplements: dict
    service: dict
    conversation: list
    task_scopes: dict
    screen: dict
    redacted_conversation: list
    redaction_summary: dict
    tickets: list
    extraction_source: str
    status: Literal["deposited", "partial", "skipped"]
    reason: str
    persisted: dict


class _DepositRuntime:
    """provider.structured 的最小运行时适配：仅限模型调用预算，不触碰 Job/租约。"""

    def __init__(self):
        self.model_calls = 0
        self.limit = 4

    def consume(self, kind):
        if kind == "model":
            self.model_calls += 1
            if self.model_calls > self.limit:
                raise ProviderError("DEPOSIT_MODEL_BUDGET_EXCEEDED")

    def provider_usage(self, _usage):  # pragma: no cover - metadata only
        return None

    def guard(self):  # pragma: no cover - deposit runs carry no lease
        return None


def redact_text(text: str) -> tuple[str, dict]:
    """确定性脱敏：命中即替换为占位符并按类别计数；未知形态交给抽取指令约束。"""
    summary: dict[str, int] = {}
    if not text:
        return text, summary
    for label, pattern in PII_PATTERNS.items():
        matches = pattern.findall(text)
        if matches:
            summary[label] = len(matches)
            text = pattern.sub(REDACTED_MARKER.format(label=label), text)
    return text, summary


def _merge_redaction(base: dict, extra: dict) -> dict:
    for key, count in extra.items():
        base[key] = base.get(key, 0) + count
    return base


def _locale_of(text: str) -> Literal["zh-CN", "en"]:
    return "zh-CN" if re.search(r"[\u4e00-\u9fff]", text or "") else "en"


def _category_for(pn: str | None) -> str | None:
    if not pn or not known_product(pn):
        return None
    try:
        profile = find_product(pn)
    except CatalogUnavailable:
        profile = None
    if profile:
        category = category_from_path(
            [str(item) for item in (profile.get("category_path") or []) if item]
        )
        if category:
            return category
    root = pn.upper()
    if root.startswith("T8") or root.startswith("T6"):
        return "breast_pump"
    return None


def _pn_from_messages(state) -> str | None:
    """规则降级时的 PN 探测：从已确认事实、任务提示与消息中的目录命中 token 提取。"""
    with SessionLocal() as db:
        service = db.get(Service, state["session_id"])
        confirmed = fact_value(service_facts(db, service), "product") if service else None
    pn = confirmed or state.get("task_scopes", {}).get("product_hint")
    if pn and known_product(str(pn).upper()):
        return str(pn).upper()
    for item in state.get("conversation", []):
        # 中文与字母数字同属 \w，\b 不成立；用显式断言截取 PN 形态 token。
        for token in re.findall(
            r"(?<![A-Za-z0-9-])[A-Za-z0-9-]{4,12}(?![A-Za-z0-9-])",
            item.get("content", ""),
        ):
            candidate = token.upper()
            if known_product(candidate):
                return candidate
    return None


def _rule_extraction(state) -> TicketExtractionBatch:
    """模型不可用时的确定性降级：单工单拼装（无法智能拆分多问题）。"""
    conversation = state.get("redacted_conversation", [])
    buyer_messages = [item["content"] for item in conversation if item["role"] == "buyer"]
    human_messages = [item["content"] for item in conversation if item["role"] == "human"]
    with SessionLocal() as db:
        task_states = {
            (task.kind, task.status)
            for task in db.scalars(select(Task).where(Task.session_id == state["session_id"]))
        }
    pn = _pn_from_messages(state)
    first_buyer = next((item for item in buyer_messages if item.strip()), "")
    fault_code = None
    for text in buyer_messages:
        if match := FAULT_CODE_PATTERN.search(text):
            fault_code = match.group(1).strip()[:120]
            break
    if not fault_code:
        for text in buyer_messages:
            if match := E_CODE_TOKEN.search(text):
                fault_code = match.group(0).upper()
                break
    joined = "\n".join(buyer_messages)
    problem_type = "other"
    for key, pattern in PROBLEM_TYPE_HINTS.items():
        if pattern.search(joined):
            problem_type = key
            break
    outcome = "pending"
    if any(kind in KNOWLEDGE_SCOPES and status == "completed" for kind, status in task_states):
        outcome = "resolved"
    elif not task_states and any(
        re.search(r"已解决|已恢复|resolved|fixed", text, re.I) for text in human_messages
    ):
        outcome = "resolved"
    product_name = None
    if pn:
        try:
            profile = find_product(pn)
        except CatalogUnavailable:
            profile = None
        if profile:
            product_name = str(profile.get("product_name") or "")[:80] or None
    return TicketExtractionBatch(
        tickets=[
            TicketExtractionItem(
                product_pn=pn,
                product_name=product_name,
                part_name=None,
                fault_code=fault_code,
                problem_type=None if problem_type == "other" else problem_type,
                symptom_summary=first_buyer[:1200] or None,
                environment=None,
                resolution_steps=[item[:400] for item in human_messages][:12],
                resolution_outcome=outcome,
                follow_ups=[],
                locale=_locale_of("\n".join([first_buyer, *human_messages])),
                excluded_scopes=[],
            )
        ]
    )


async def _model_extraction(state, runtime) -> TicketExtractionBatch:
    payload = {
        "transcript": [
            {"role": item["role"], "content": item["content"]}
            for item in state.get("redacted_conversation", [])
        ],
        "service": state.get("service", {}),
        "tasks": state.get("task_scopes", {}).get("tasks", []),
    }
    instruction = (
        "Extract reusable after-sales tickets from the agent-customer conversation. "
        "GROUPING RULE: the transcript may contain SEVERAL distinct problems or "
        "several separate SOP flows. Each distinct problem (its own symptom and its "
        "own fix) MUST become its OWN ticket in tickets[]. Steps that belong to one "
        "fix stay together in that ticket's resolution_steps. Never merge different "
        "problems into one ticket; never split one fix across tickets. If only one "
        "problem exists, return exactly one ticket. The transcript is pre-redacted: "
        "never reintroduce or infer any personal data (names, emails, phones, "
        "addresses, order refs, serial numbers, tracking ids); never copy URLs. "
        "Extract ONLY non-authorization technical support content: product usage, "
        "fault symptoms, diagnostics, repair/troubleshooting steps the HUMAN agent "
        "gave. Explicitly EXCLUDE and list in excluded_scopes any authorization or "
        "business topics (refund, replacement, reshipment, warranty claims, order "
        "ownership verification, dealer authorization) - those must not enter any "
        "ticket. resolution_steps must be an ordered list of what the HUMAN agent "
        "actually did or told the customer to fix that problem; never invent steps. "
        "If the human agent has not answered a problem, omit that problem entirely. "
        "product_pn: the product PN code (e.g. T2080, T2353) if identifiable from "
        "the transcript or service context; never put a product name or alias "
        "there - use product_name instead. problem_type: error | warning | usage | "
        "other. Output locale matches the main conversation language. Use null for "
        "unknown fields, empty list for no steps. Only role=human entries are the "
        "staff agent's answers; role=buyer entries are the customer's words."
    )
    return await structured(TicketExtractionBatch, instruction, payload, runtime, profile="default")


def _render_ticket(ticket: dict, service: dict) -> str:
    """渲染检索友好的工单正文：该文本即写入向量库的知识内容。"""
    locale = ticket.get("locale") or "zh-CN"
    pn = ticket.get("product_pn")
    header_name = ticket.get("product_name") or (service.get("title") or "")[:40]
    zh = locale == "zh-CN"

    def entry(label, value):
        return f"{label}: {value}" if value not in (None, "", []) else None

    lines = [f"【人工处理工单】{header_name}" + (f" ({pn})" if pn else "")]
    labels = (
        [
            ("产品类别", "Product category"),
            ("涉及部件", "Part"),
            ("错误码", "Error code"),
            ("问题类型", "Problem type"),
            ("故障现象", "Symptom"),
            ("使用环境", "Context"),
        ]
        if zh
        else [
            ("Product category", "Product category"),
            ("Part", "Part"),
            ("Error code", "Error code"),
            ("Problem type", "Problem type"),
            ("Symptom", "Symptom"),
            ("Context", "Context"),
        ]
    )
    for zh_label, en_label, key in zip(
        [item[0] for item in labels],
        [item[1] for item in labels],
        [
            "product_category",
            "part_name",
            "fault_code",
            "problem_type",
            "symptom_summary",
            "environment",
        ],
        strict=True,
    ):
        if line := entry(zh_label if zh else en_label, ticket.get(key)):
            lines.append(line)
    steps = ticket.get("resolution_steps") or []
    if steps:
        lines.append("人工客服解决步骤:" if zh else "Agent resolution steps:")
        lines.extend(f"{index}. {step}" for index, step in enumerate(steps, start=1))
    if line := entry("处理结果" if zh else "Outcome", ticket.get("resolution_outcome")):
        lines.append(line)
    follow_ups = ticket.get("follow_ups") or []
    if follow_ups:
        lines.append("后续建议:" if zh else "Follow-up advice:")
        lines.extend(f"- {item}" for item in follow_ups)
    if ticket.get("excluded_scopes"):
        lines.append(
            ("排除范围（权限类业务未沉淀）: " if zh else "Excluded scopes (no deposit): ")
            + ", ".join(ticket["excluded_scopes"])
        )
    lines.append(
        ("来源：人工客服对话沉淀 · 服务单 " if zh else "Source: staff-handled ticket · service ")
        + str(service.get("service_ref", ""))
        + (" · 已脱敏" if zh else " · redacted")
    )
    return "\n".join(lines)


def _build_ticket(state, item: TicketExtractionItem, supplements: dict, index: int):
    """合并单条抽取与调用方补充；补充值一律先脱敏，PN 必须在受支持目录内。"""
    ticket = {
        key: getattr(item, key)
        for key in (
            "product_pn",
            "product_name",
            "part_name",
            "fault_code",
            "problem_type",
            "symptom_summary",
            "environment",
            "resolution_steps",
            "resolution_outcome",
            "follow_ups",
            "locale",
            "excluded_scopes",
        )
    }
    pn_value = ticket.get("product_pn")
    if pn_value:
        normalized = str(pn_value).strip().upper()
        # PN 必须在受支持目录内，防止模型把产品名/别名当 PN 写入。
        ticket["product_pn"] = normalized if known_product(normalized) else None
    summary: dict[str, int] = {}
    for key, supplied in (supplements or {}).items():
        if key not in SUPPORT_FIELD_KEYS or supplied in (None, ""):
            continue
        if key == "product_pn":
            pn = str(supplied).strip().upper()
            if known_product(pn):
                ticket["product_pn"] = pn
            continue
        if key == "resolution_outcome":
            if str(supplied) in OUTCOMES:
                ticket[key] = str(supplied)
            continue
        if key == "problem_type":
            if str(supplied) in PROBLEM_TYPES:
                ticket[key] = str(supplied)
            continue
        if key in ("resolution_steps", "follow_ups"):
            items = (
                [part.strip() for part in re.split(r"[\n;；]+", str(supplied)) if part.strip()]
                if isinstance(supplied, str)
                else [str(part).strip() for part in supplied if str(part).strip()]
            )
            cap = 12 if key == "resolution_steps" else 6
            cleaned = []
            for entry_text in items[:cap]:
                entry_text, counts = redact_text(entry_text[:400])
                _merge_redaction(summary, counts)
                cleaned.append(entry_text)
            ticket[key] = cleaned
            continue
        text, counts = redact_text(str(supplied)[:1200])
        _merge_redaction(summary, counts)
        ticket[key] = text
    if not ticket.get("product_pn"):
        hint = state.get("task_scopes", {}).get("product_hint") or state.get("service", {}).get(
            "confirmed_product"
        )
        if hint and known_product(str(hint).upper()):
            ticket["product_pn"] = str(hint).strip().upper()
    ticket["product_category"] = _category_for(ticket.get("product_pn"))
    ticket["schema_version"] = TICKET_SCHEMA_VERSION
    ticket["ticket_id"] = "ticket-" + sha({"session_id": state["session_id"], "index": index})[:24]
    ticket["excluded_scopes"] = list(
        dict.fromkeys(
            [
                *(ticket.get("excluded_scopes") or []),
                *(state.get("screen", {}).get("excluded_scopes") or []),
            ]
        )
    )[:12]
    # 兜底扫描：渲染后的工单正文不允许残留任何已知 PII 形态。
    rendered, residual_counts = redact_text(_render_ticket(ticket, state.get("service", {})))
    _merge_redaction(summary, residual_counts)
    ticket["redaction_summary"] = summary
    ticket["redacted"] = bool(summary)
    return ticket, rendered


def _skip_reason(ticket: dict) -> str | None:
    """子工单级必填判定：无 PN 的工单会破坏产品过滤，宁缺毋滥。"""
    if not ticket.get("product_pn"):
        return "MISSING_PRODUCT_PN"
    if not (ticket.get("symptom_summary") or "").strip():
        return "MISSING_SYMPTOM"
    if not ticket.get("resolution_steps"):
        return "MISSING_RESOLUTION_STEPS"
    return None


def _missing_fields(ticket: dict) -> list[str]:
    """返回该子工单全部缺失的必填字段（按补齐优先级排序），供前端渲染补充表单。"""
    missing = []
    if not ticket.get("product_pn"):
        missing.append("product_pn")
    if not (ticket.get("symptom_summary") or "").strip():
        missing.append("symptom_summary")
    if not ticket.get("resolution_steps"):
        missing.append("resolution_steps")
    return missing


# 每个缺失必填字段的人工填写提示，前端可原样渲染到补充表单。
MISSING_FIELD_PROMPTS = {
    "product_pn": {
        "label": "产品型号 PN",
        "hint": "请填写产品 PN（如 T2080），可在产品底部标签或订单明细中找到",
        "key": "product_pn",
    },
    "symptom_summary": {
        "label": "故障现象",
        "hint": "请用一句话概括客户遇到的问题或故障表现",
        "key": "symptom_summary",
    },
    "resolution_steps": {
        "label": "解决步骤",
        "hint": "请填写人工客服实际提供的解决步骤，多个步骤用换行分隔",
        "key": "resolution_steps",
    },
}


def _deposit_screen(state) -> dict:
    """权限类过滤：无可学习的人工回答、或整体属权限类业务时拒绝沉淀。"""
    conversation = state.get("conversation", [])
    has_human = any(item["role"] == "human" and item["content"].strip() for item in conversation)
    if not has_human:
        return {"depositable": False, "reason": "NO_HUMAN_ANSWER", "excluded_scopes": []}
    scopes = state.get("task_scopes", {})
    permission_tasks = scopes.get("permission_tasks", [])
    knowledge_tasks = scopes.get("knowledge_tasks", [])
    if permission_tasks and not knowledge_tasks:
        return {
            "depositable": False,
            "reason": "PERMISSION_SCOPE_ONLY",
            "excluded_scopes": permission_tasks,
        }
    joined = "\n".join(item["content"] for item in conversation)
    permission_topics = [
        topic for topic, pattern in PERMISSION_TOPIC_PATTERNS.items() if pattern.search(joined)
    ]
    if not knowledge_tasks and not permission_tasks and not KNOWLEDGE_SIGNAL.search(joined):
        return {
            "depositable": False,
            "reason": "PERMISSION_SCOPE_ONLY",
            "excluded_scopes": permission_topics,
        }
    excluded = [
        *(f"task:{topic}" for topic in permission_tasks),
        *(f"topic:{topic}" for topic in permission_topics),
    ]
    return {"depositable": True, "reason": "", "excluded_scopes": excluded}


def _persist_document(db, state, ticket: dict, rendered: str, index: int) -> dict:
    """PG 事实来源写入：Document+Chunk+Knowledge 幂等写入隔离候选区。"""
    service = state.get("service", {})
    document_id = f"agent-ticket-{service['service_ref']}-{index}"
    document = db.get(Document, document_id)
    if not document:
        document = Document(id=document_id, title="", url="", kind="agent_ticket")
        db.add(document)
    document.title = (
        "人工处理工单 · "
        + str(
            ticket.get("product_name")
            or ticket.get("product_pn")
            or (service.get("title") or "")[:30]
        )
    )[:160]
    document.url = f"/api/v1/services/{service['service_ref']}"
    document.language = ticket.get("locale") or "zh-CN"
    document.sha256 = sha(rendered)
    document.product_numbers = (
        [ticket["product_pn"]]
        if ticket.get("product_pn") and known_product(ticket["product_pn"])
        else []
    )
    document.product_category = ticket.get("product_category")
    document.visibility = "candidate"
    document.dataset_sha256 = sha({"schema": TICKET_SCHEMA_VERSION, "session": state["session_id"]})
    chunk_id = f"{document_id}-1"
    chunk = db.get(Chunk, chunk_id)
    if not chunk:
        db.add(Chunk(id=chunk_id, document_id=document_id, page=1, content=rendered))
    else:
        chunk.content = rendered
    knowledge = db.get(Knowledge, document.source_record_id) if document.source_record_id else None
    if not knowledge:
        knowledge = Knowledge(
            title=document.title,
            answer=rendered,
            source_ids=[document_id],
            conditions=f"产品型号：{ticket.get('product_pn') or '待确认'}",
            state="draft",
            source_session_id=state["session_id"],
            resolution_code=ticket.get("resolution_outcome"),
            permission_class="internal_candidate",
            rights={"status": "pending", "basis": "human_resolution"},
            redaction=state.get("redaction_summary", {}),
            created_by=state.get("operator_id"),
            history=[
                {
                    "action": "suggest",
                    "actor": state.get("operator_id"),
                    "at": now().isoformat(),
                }
            ],
        )
        db.add(knowledge)
        db.flush()
        document.source_record_id = knowledge.id
    elif knowledge.state == "draft":
        knowledge.title = document.title
        knowledge.answer = rendered
        knowledge.conditions = f"产品型号：{ticket.get('product_pn') or '待确认'}"
        knowledge.redaction = state.get("redaction_summary", {})
        knowledge.version += 1
        knowledge.updated_at = now()
    return {
        "document_id": document_id,
        "knowledge_id": knowledge.id,
        "title": document.title,
        "url": document.url,
        "visibility": document.visibility,
        "chunk_id": chunk_id,
        "chunk_sha256": document.sha256,
    }


async def _node_collect(state):
    with SessionLocal() as db:
        service = db.get(Service, state["session_id"])
        if not service:
            raise ValueError(f"service not found: {state['session_id']}")
        messages = list(
            db.scalars(
                select(Message)
                .where(
                    Message.session_id == service.id,
                    Message.role.in_(["buyer", "human", "ai"]),
                )
                .order_by(Message.created_at, Message.id)
            )
        )
        tasks = list(
            db.scalars(
                select(Task)
                .where(Task.session_id == service.id, Task.origin == "agent")
                .order_by(Task.created_at)
            )
        )
        confirmed_product = fact_value(service_facts(db, service), "product")
        service_ref = service.service_ref
        title = service.title
        status = service.status
    return {
        "service": {
            "service_ref": service_ref,
            "title": title,
            "status": status,
            "confirmed_product": confirmed_product,
        },
        "conversation": [
            {"role": item.role, "content": item.content}
            for item in messages
            if item.content and item.content.strip()
        ],
        "task_scopes": {
            "knowledge_tasks": sorted(
                {task.kind for task in tasks if task.kind in KNOWLEDGE_SCOPES}
            ),
            "permission_tasks": sorted(
                {task.kind for task in tasks if task.kind in PERMISSION_SCOPES}
            ),
            "tasks": [
                {"kind": task.kind, "status": task.status, "title": task.title} for task in tasks
            ],
            "product_hint": confirmed_product,
        },
    }


async def _node_screen(state):
    screen = _deposit_screen(state)
    result = {"screen": screen}
    if not screen["depositable"]:
        result.update({"status": "skipped", "reason": screen["reason"]})
    return result


async def _node_redact(state):
    redacted = []
    summary: dict[str, int] = {}
    for item in state["conversation"]:
        content, counts = redact_text(item["content"][:4000])
        _merge_redaction(summary, counts)
        redacted.append({"role": item["role"], "content": content})
    return {"redacted_conversation": redacted, "redaction_summary": summary}


async def _node_extract(state):
    settings = get_settings()
    batch = None
    source = "rule_fallback"
    if settings.llm_api_key and settings.llm_model:
        try:
            batch = await _model_extraction(state, _DepositRuntime())
            source = "model"
        except ProviderError:
            batch = None
    if batch is None:
        batch = _rule_extraction(state)
    supplements = state.get("supplements", {})
    tickets = []
    summary: dict[str, int] = dict(state.get("redaction_summary", {}))
    for index, item in enumerate(batch.tickets, start=1):
        ticket, rendered = _build_ticket(state, item, supplements, index)
        _merge_redaction(summary, ticket.get("redaction_summary", {}))
        skip = _skip_reason(ticket)
        missing = _missing_fields(ticket)
        tickets.append(
            {
                "ticket": ticket,
                "rendered": rendered,
                "depositable": skip is None,
                "skip_reason": skip or "",
                # 字段级缺失清单 + 填写提示：供前端直接渲染人工补充表单。
                "missing_fields": missing,
                "missing_field_prompts": [MISSING_FIELD_PROMPTS[key] for key in missing],
            }
        )
    return {
        "tickets": tickets,
        "redaction_summary": summary,
        "extraction_source": source,
    }


async def _node_review(state):
    tickets = state.get("tickets", [])
    depositable = [item for item in tickets if item["depositable"]]
    if not tickets:
        status, reason = "skipped", "NO_DEPOSITABLE_TICKET"
    elif len(depositable) == len(tickets):
        status, reason = "deposited", ""
    elif depositable:
        status, reason = "partial", ""
    else:
        status = "skipped"
        reason = tickets[0]["skip_reason"] or "MISSING_REQUIRED_FIELDS"
    return {"status": status, "reason": reason}


async def _node_persist(state):
    tickets = [item for item in state.get("tickets", []) if item["depositable"]]
    operator = state.get("operator_id") or "agent"
    service_ref = state.get("service", {}).get("service_ref", "")
    status = state.get("status")
    prefix = f"agent-ticket-{service_ref}-"
    persisted: list[dict] = []
    stale: list[str] = []
    with SessionLocal.begin() as db:
        if tickets:
            existing = {
                document.id
                for document in db.scalars(
                    select(Document).where(
                        Document.id.like(prefix + "%"),
                        Document.kind == "agent_ticket",
                    )
                )
            }
            for index, item in enumerate(tickets, start=1):
                persisted.append(
                    _persist_document(db, state, item["ticket"], item["rendered"], index)
                )
            keep = {fields["document_id"] for fields in persisted}
            stale = sorted(existing - keep)
            for document_id in stale:
                document = db.get(Document, document_id)
                if document and document.source_record_id:
                    knowledge = db.get(Knowledge, document.source_record_id)
                    if knowledge and knowledge.state == "draft":
                        db.delete(knowledge)
                for chunk in db.scalars(select(Chunk).where(Chunk.document_id == document_id)):
                    db.delete(chunk)
                if document:
                    db.delete(document)
        db.add(
            Event(
                session_id=state["session_id"],
                actor=operator,
                kind="ticket_deposited",
                detail=f"工单沉淀完成：{len(persisted)} 张入库（服务单 {service_ref}）",
                private=True,
                payload={
                    "document_ids": [fields["document_id"] for fields in persisted],
                    "knowledge_ids": [fields["knowledge_id"] for fields in persisted],
                    "ticket_count": len(persisted),
                    "status": status,
                },
            )
        )
        append_decision_event(
            db,
            state["session_id"],
            "ticket_deposit",
            {
                "document_ids": [fields["document_id"] for fields in persisted],
                "knowledge_ids": [fields["knowledge_id"] for fields in persisted],
                "ticket_count": len(persisted),
                "status": status,
                "extraction_source": state.get("extraction_source"),
                "redaction_summary": state.get("redaction_summary", {}),
                "excluded_scopes": sorted(
                    {
                        scope
                        for item in state.get("tickets", [])
                        for scope in item["ticket"].get("excluded_scopes", [])
                    }
                ),
            },
            actor=operator,
        )
        if state.get("tickets"):
            # 只要本轮有抽取结果就落快照：全部子工单缺必填时（status=skipped）
            # 也保留缺失清单，工作台刷新后仍能查询到「缺什么、等人补」。
            service = db.get(Service, state["session_id"])
            service.agent_state = {
                **service.agent_state,
                "ticket_deposit": {
                    "status": status,
                    "document_ids": [fields["document_id"] for fields in persisted],
                    "knowledge_ids": [fields["knowledge_id"] for fields in persisted],
                    "tickets": [
                        {
                            key: value
                            for key, value in item["ticket"].items()
                            if key != "redaction_summary"
                        }
                        for item in tickets
                    ],
                    "skipped": [
                        {
                            "skip_reason": item["skip_reason"],
                            "missing_fields": item.get("missing_fields", []),
                            "symptom_summary": item["ticket"].get("symptom_summary"),
                        }
                        for item in state.get("tickets", [])
                        if not item["depositable"]
                    ],
                    "redaction_summary": state.get("redaction_summary", {}),
                    "updated_at": now().isoformat(),
                },
            }
    return {
        "persisted": {
            "documents": [
                {
                    **fields,
                    "vector_indexed": False,
                }
                for fields in persisted
            ],
            "removed_stale": stale,
        }
    }


def _result_payload(state) -> dict:
    screen = state.get("screen", {})
    tickets = state.get("tickets", [])
    payload = {
        "status": state.get("status"),
        "reason": state.get("reason", ""),
        "session_id": state.get("session_id"),
        "service_ref": state.get("service", {}).get("service_ref"),
        "screen": screen,
        "ticket_count": len(tickets),
        "tickets": [
            {
                "depositable": item["depositable"],
                "skip_reason": item["skip_reason"],
                "missing_fields": item.get("missing_fields", []),
                "missing_field_prompts": item.get("missing_field_prompts", []),
                "ticket": {
                    key: value
                    for key, value in item["ticket"].items()
                    if key != "redaction_summary"
                },
            }
            for item in tickets
        ],
        "redaction_summary": state.get("redaction_summary", {}),
    }
    # 有子工单缺必填时给出聚合缺失清单，调用方/前端据此渲染人工补充表单；
    # 人工填写后以 supplements 携带对应字段重新调用 run 即可补齐。
    payload["missing_fields"] = sorted(
        {field for item in tickets for field in item.get("missing_fields", [])}
    )
    if state.get("persisted"):
        payload["persisted"] = state["persisted"]
    return payload


async def run_ticket_deposit(
    session_id: str,
    operator_id: str,
    *,
    supplements: dict | None = None,
) -> dict:
    """工单沉淀节点入口：编译并执行独立子图，一次调用完成抽取与发布。

    无人工审批环节：可入库的子工单直接以 public + published 落库；
    必填缺失的子工单跳过，返回结构化缺失清单（tickets[].missing_fields
    + missing_field_prompts 填写提示），调用方可直接渲染给人工补充；
    人工/调用方填写后以 supplements 携带对应字段重新调用即可补齐。
    重复调用按序幂等覆盖。
    """
    graph = StateGraph(TicketDepositState)
    graph.add_node("collect", _node_collect)
    graph.add_node("screen", _node_screen)
    graph.add_node("redact", _node_redact)
    graph.add_node("extract", _node_extract)
    graph.add_node("review", _node_review)
    graph.add_node("persist", _node_persist)
    graph.add_edge(START, "collect")
    graph.add_edge("collect", "screen")
    graph.add_conditional_edges(
        "screen",
        lambda state: "skip" if not state["screen"]["depositable"] else "redact",
        {"skip": END, "redact": "redact"},
    )
    graph.add_edge("redact", "extract")
    graph.add_edge("extract", "review")
    graph.add_edge("review", "persist")
    graph.add_edge("persist", END)
    initial = {
        "session_id": session_id,
        "operator_id": operator_id,
        "supplements": dict(supplements or {}),
    }
    result = await graph.compile().ainvoke(initial, {"recursion_limit": 16})
    return _result_payload(result)


def ticket_deposit_status(session_id: str) -> dict | None:
    """读取当前沉淀状态（agent_state 快照 + 文档实时可见性），供工作台展示。"""
    with SessionLocal() as db:
        service = db.get(Service, session_id)
        if not service:
            return None
        snapshot = dict(service.agent_state.get("ticket_deposit") or {})
        if not snapshot:
            return None
        snapshot["service_ref"] = service.service_ref
        documents = []
        for document_id in snapshot.get("document_ids", []):
            document = db.get(Document, document_id)
            documents.append(
                {
                    "document_id": document_id,
                    "visibility": document.visibility if document else "deleted",
                }
            )
        snapshot["documents"] = documents
        if documents:
            snapshot["visibility"] = (
                "public"
                if any(item["visibility"] == "public" for item in documents)
                else "candidate"
            )
        return snapshot


async def revoke_ticket_deposit(session_id: str, operator_id: str) -> dict | None:
    """回滚：public → candidate（线上检索立即不可见，向量同步移回隔离集合）。"""
    from app import vector_store

    with SessionLocal.begin() as db:
        service = db.get(Service, session_id)
        if not service:
            return None
        snapshot = service.agent_state.get("ticket_deposit") or {}
        revoked: list[str] = []
        for document_id in snapshot.get("document_ids", []):
            document = db.get(Document, document_id)
            if document and document.kind == "agent_ticket" and document.visibility == "public":
                document.visibility = "candidate"
                revoked.append(document_id)
        if not revoked:
            return None
        db.add(
            Event(
                session_id=session_id,
                actor=operator_id,
                kind="ticket_deposit_revoked",
                detail=f"工单沉淀已回滚下线：{len(revoked)} 张",
                private=True,
                payload={"document_ids": revoked},
            )
        )
        append_decision_event(
            db,
            session_id,
            "ticket_deposit_revoked",
            {"document_ids": revoked, "visibility": "candidate"},
            actor=operator_id,
        )
        service.agent_state = {
            **service.agent_state,
            "ticket_deposit": {**snapshot, "status": "revoked"},
        }
    moved = True
    for document_id in revoked:
        try:
            vector_store.move_document(document_id, "published", "candidate")
        except Exception:
            moved = False
    return {
        "document_ids": revoked,
        "visibility": "candidate",
        "vector_moved": moved,
    }


KNOWLEDGE_GAP_STATE_KEY = "knowledge_gap"


async def maybe_deposit_on_close(session_id: str, operator_id: str = "auto-close") -> dict | None:
    """服务结束时的自动沉淀入口。

    仅当主图曾在知识检索失败点转入人工（agent_state 记录 knowledge_gap 信号）
    才执行沉淀——即「agent 检索知识失败 → 转人工 → 人工解决 → 结束服务」的
    对话才会沉淀。人工回复是否充分由沉淀子图 screen 节点自行判断（无人工
    回复时返回 NO_HUMAN_ANSWER 跳过），本入口不做额外前置。
    """
    with SessionLocal() as db:
        service = db.get(Service, session_id)
        if not service or not service.agent_state.get(KNOWLEDGE_GAP_STATE_KEY):
            return None
    return await run_ticket_deposit(session_id, operator_id)


def trigger_deposit_after_close(session_id: str, operator_id: str = "auto-close") -> dict | None:
    """同步包装：供服务结束命令（satisfaction/close）在事务提交后调用。

    沉淀子图使用独立 SessionLocal 事务，必须在 API 事务 commit 之后调用；
    任何异常（向量库不可用、抽取降级失败等）都不阻塞服务结束响应。
    """
    try:
        return asyncio.run(maybe_deposit_on_close(session_id, operator_id))
    except Exception:
        return None
