"""Conversation policy before entering the deterministic refund workflow."""

import re
from typing import Literal

RefundStep = Literal[
    "ask_reason",
    "offer_help",
    "try_help",
    "continue_return",
    "close_return",
]

_CONTINUE = re.compile(
    r"(?:直接|继续|马上|立刻|就是要|只想|仍然|还是).{0,8}(?:退货|退款)|"
    r"(?:不想|不用|不要|拒绝).{0,8}(?:排查|解决|维修|处理)|"
    r"\b(?:continue|proceed|just want|still want).{0,16}(?:return|refund)\b|"
    r"\b(?:no|skip).{0,10}troubleshoot",
    re.I,
)
_TRY_HELP = re.compile(
    r"(?:先|可以|愿意|帮我|尝试).{0,8}(?:排查|解决|看看|处理|修复)|"
    r"(?:排查|解决|看看|处理|修复).{0,8}(?:一下|吧|可以)|"
    r"\b(?:try|start|do).{0,12}(?:troubleshoot|fix|help)\b",
    re.I,
)
_CANCEL = re.compile(
    r"(?:解决了|已经好了|恢复正常|不用退了|不退了|取消退货|取消退款)|"
    r"\b(?:resolved|fixed|working now|cancel).{0,12}(?:return|refund)?\b",
    re.I,
)
_REASON = re.compile(
    r"(?:坏|故障|问题|不能|无法|不(?:工作|启动|充电|上电|联网|出水|回充)|"
    r"充不上|闪烁|异响|噪音|漏液|漏水|破损|划痕|缺少|少发|漏发|错发|"
    r"延迟|质量|不喜欢|不合适|买错|重复购买|与描述不符|体验差)|"
    r"\b(?:broken|defect|issue|problem|not working|will not|cannot|damaged|"
    r"missing|wrong item|late|quality|do not like|does not fit)\b",
    re.I,
)


def latest_buyer_message(db, service, emotion_state: dict) -> str:
    """Read the buyer utterance that produced the current emotion state."""
    history = emotion_state.get("history") or []
    message_id = history[-1].get("source_message_id") if history else None
    if not message_id:
        return ""
    from app.db import Message

    message = db.get(Message, message_id)
    return message.content.strip() if message and message.role == "buyer" else ""


def has_reason(message: str, symptom: str = "") -> bool:
    return bool(_REASON.search(message) or _REASON.search(symptom or ""))


def next_refund_step(
    message: str,
    previous: dict | None,
    *,
    reason_known: bool,
) -> RefundStep:
    """Return the next conversational step; explicit return requests always win."""
    previous = previous or {}
    status = previous.get("status", "")
    if _CANCEL.search(message):
        return "close_return"
    if _CONTINUE.search(message):
        return "continue_return"
    if status == "proceeding":
        return "continue_return"
    if status == "help_offered":
        return "try_help" if _TRY_HELP.search(message) else "continue_return"
    if status in {"awaiting_issue", "troubleshooting"}:
        return "try_help"
    if status == "reason_requested":
        return "offer_help"
    return "offer_help" if reason_known else "ask_reason"


def refund_intake_directive(
    db,
    service,
    business,
    diagnostic,
    understanding: dict,
    emotion_state: dict,
    locale: str,
) -> dict:
    """Advance pre-refund dialogue state and return an optional response directive."""
    current_message = latest_buyer_message(db, service, emotion_state)
    intake = dict(service.agent_state.get("refund_intake") or {})
    reason_known = bool(intake.get("reason")) or has_reason(
        current_message,
        "\n".join(
            filter(
                None,
                [
                    understanding.get("symptom", ""),
                    getattr(business, "detail", ""),
                    getattr(diagnostic, "detail", "") if diagnostic else "",
                ],
            )
        ),
    )
    step = next_refund_step(current_message, intake, reason_known=reason_known)
    if step == "ask_reason":
        service.agent_state = {
            **service.agent_state,
            "refund_intake": {"status": "reason_requested"},
        }
        content = (
            "I can help with the return. What is the main reason for it? "
            "I can first try one quick solution; if you prefer not to troubleshoot, "
            "reply “continue return.”"
            if locale == "en"
            else "可以帮您处理退货。请先告诉我主要退货原因；我可以先尝试一次快速解决，"
            "如果您不想排查，直接回复“继续退货”即可。"
        )
        return {"content": content, "kind": "clarification", "next_action": "reply"}
    if step == "close_return":
        business.status = "completed"
        business.resolution = "buyer_cancelled_after_issue_resolved"
        service.agent_state = {
            **service.agent_state,
            "refund_intake": {**intake, "status": "closed"},
        }
        content = (
            "The return request has been closed because the issue is resolved."
            if locale == "en"
            else "好的，问题已经解决，本次退货申请不再继续。"
        )
        return {"content": content, "kind": "text", "next_action": "none"}
    if step == "offer_help":
        service.agent_state = {
            **service.agent_state,
            "refund_intake": {
                "status": "help_offered",
                "reason": (intake.get("reason") or current_message)[:600],
            },
        }
        content = (
            "I understand the reason. Would you like me to try one quick solution first? "
            "Reply “try troubleshooting,” or reply “continue return” to proceed now."
            if locale == "en"
            else "退货原因已了解。是否愿意先让我尝试一次快速解决？"
            "回复“先排查”即可开始；不需要排查时回复“继续退货”，我会直接进入退货流程。"
        )
        return {"content": content, "kind": "clarification", "next_action": "reply"}
    if step == "try_help":
        service.agent_state = {
            **service.agent_state,
            "refund_intake": {
                **intake,
                "status": "troubleshooting" if diagnostic else "awaiting_issue",
                "reason": intake.get("reason") or current_message[:600],
            },
        }
        if not diagnostic:
            content = (
                "Please briefly describe the product problem, and I will start with "
                "the most relevant official troubleshooting step."
                if locale == "en"
                else "请简要描述产品遇到的问题，我会先提供最相关的一步官方排查方法。"
            )
            return {"content": content, "kind": "clarification", "next_action": "reply"}
        return {"defer": not diagnostic.state.get("sop_exhausted")}
    service.agent_state = {
        **service.agent_state,
        "refund_intake": {**intake, "status": "proceeding"},
    }
    return {"defer": False}


def current_message_image_id(db, run_id: str | None) -> str | None:
    """Return the first image attached to the message that triggered this run."""
    if not run_id:
        return None
    from sqlalchemy import select

    from app.db import Attachment, Job, Message

    job = db.get(Job, run_id)
    message = db.get(Message, job.message_id) if job and job.message_id else None
    refs = list(message.attachment_refs or []) if message else []
    if not refs:
        return None
    return db.scalar(
        select(Attachment.id)
        .where(
            Attachment.id.in_(refs),
            Attachment.mime.like("image/%"),
        )
        .limit(1)
    )


def current_message_has_image(db, run_id: str | None) -> bool:
    return current_message_image_id(db, run_id) is not None


def purchase_review_directive(
    service,
    *,
    image_received: bool,
    proof_id: str | None = None,
    diagnostic,
    locale: str,
) -> dict | None:
    """Keep AI in control while unverified purchase evidence awaits review."""
    review = dict(service.agent_state.get("purchase_review") or {})
    if not image_received and review.get("status") != "pending":
        return None
    pending = {
        **review,
        "status": "pending",
        "conversation_controller": "ai",
    }
    if proof_id:
        pending["proof_id"] = proof_id
    service.agent_state = {
        **service.agent_state,
        "purchase_review": pending,
    }
    if diagnostic and not diagnostic.state.get("sop_exhausted"):
        return {"defer": True}
    content = (
        "The purchase proof has been received and is pending verification. "
        "The AI assistant will continue this conversation; a staff member will only be "
        "requested if the evidence cannot be verified or an authorized action is required."
        if locale == "en"
        else "购买凭证已收到并等待核验。当前仍由AI客服继续接待；"
        "只有凭证无法核验、存在冲突或需要授权办理时，才会请求工作人员介入。"
    )
    return {"content": content, "kind": "clarification", "next_action": "reply"}
