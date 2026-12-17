from sqlalchemy import select

from app.agent.domain import TERMINAL, facts
from app.db import Attachment, Job, Message, Service, SessionLocal, Task


def load_context(state):
    with SessionLocal() as db:
        service = db.get(Service, state["session_id"])
        job = db.get(Job, state["run_id"])
        msg = db.get(Message, state["source_message_id"])
        prior_product_scope = service.agent_state.get("product_scope") or {}
        content = msg.content
        voice_acoustic = (msg.input_context or {}).get("voice_acoustic") or {}
        known = {
            k: e.value.get("value")
            for k, e in facts(db, service).items()
            if e.status == "confirmed"
        }
        # 本轮开始时产品是否缺失：用于识别「确认型号」轮（本轮把产品从
        # 无到有确认），该轮 dialogue_act 常被模型归为 acknowledgement，
        # 路由须放行进 dispatch 完成知识检索，不能按应答语短路。
        product_was_missing = "product" not in known
        history = conversation_history(db, service, msg.id)
        product_context = service.agent_state.get("product_context") or {}
        task_context = [
            {
                "kind": task.kind,
                "detail": task.detail[:1200],
                "status": task.status,
                "action": task.state.get("action", "none"),
            }
            for task in active_tasks(db, service)[-5:]
        ]
        care_card = service.agent_state.get("care_card") or {}
        care_context = {
            key: care_card.get(key)
            for key in ("open_tasks", "recent_resolutions", "follow_ups")
            if care_card.get(key)
        }
        media_items = []
        if job.use_images:
            attachment_refs = list(msg.attachment_refs or [])
            if attachment_refs:
                attached = list(
                    db.scalars(
                        select(Attachment).where(
                            Attachment.session_id == service.id,
                            Attachment.id.in_(attachment_refs),
                            Attachment.mime.like("image/%") | Attachment.mime.like("video/%"),
                        )
                    )
                )
                attached_by_id = {item.id: item for item in attached}
                media_items = [
                    attached_by_id[item_id]
                    for item_id in attachment_refs
                    if item_id in attached_by_id
                ][:8]
            else:
                # Compatibility for jobs created before message-level attachment binding.
                media_items = list(
                    db.scalars(
                        select(Attachment)
                        .where(
                            Attachment.session_id == service.id,
                            Attachment.mime.like("image/%") | Attachment.mime.like("video/%"),
                        )
                        .order_by(Attachment.created_at.desc())
                        .limit(2)
                    )
                )
    return {
        "content": content,
        "voice_acoustic": voice_acoustic,
        "known": known,
        "product_was_missing": product_was_missing,
        "history": history,
        "product_context": product_context,
        "task_context": task_context,
        "care_context": care_context,
        "media_items": media_items,
        "prior_product_scope": prior_product_scope,
    }


def active_tasks(db, service):
    return list(
        db.scalars(
            select(Task)
            .where(
                Task.session_id == service.id,
                Task.origin == "agent",
                Task.status.not_in(TERMINAL),
            )
            .order_by(Task.created_at)
        )
    )


def conversation_history(
    db,
    service,
    source_message_id,
    limit=12,
    max_chars=6000,
    tail_limit=20,
    tail_max_chars=1200,
):
    """短期记忆窗口：预算内最近消息原文 + 更早消息的确定性摘要。

    摘要覆盖"消息条数超出 limit 或字符预算超出 max_chars"而被窗口
    挤出的消息，是对原文的截断压缩（不生成新内容，不新增期限与保
    证），保证长会话头部的故障描述不会随窗口滚动而消失。
    """
    source = db.get(Message, source_message_id)
    if not source or source.session_id != service.id:
        return []
    rows = list(
        db.scalars(
            select(Message)
            .where(
                Message.session_id == service.id,
                Message.created_at < source.created_at,
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit + tail_limit)
        )
    )
    window_candidates = rows[:limit]
    tail_candidates = rows[limit:]
    window_budget = max_chars - tail_max_chars if tail_candidates else max_chars
    window_rows = []
    used = 0
    for item in window_candidates:
        content = item.content.strip()[:1200]
        if not content:
            continue
        remaining = window_budget - used
        if remaining <= 0:
            break
        content = content[:remaining]
        window_rows.append((item, content))
        used += len(content)
    # 预算截断后未进窗口的候选（较新）与窗口外的更早消息一起降级进摘要；
    # 列表保持时间倒序，遍历时取反即为会话头部优先。
    summary_sources = window_candidates[len(window_rows) :] + tail_candidates
    tail_text = ""
    if summary_sources:
        # 条目越多每行配额越小，保证尽可能多的被挤出消息留下痕迹。
        per_line = min(160, max(40, tail_max_chars // len(summary_sources)))
        lines = []
        used = 0
        for item in reversed(summary_sources):  # 会话头部优先保留。
            content = item.content.strip()[:per_line]
            if not content:
                continue
            remaining = tail_max_chars - used
            if remaining <= 0:
                break
            content = content[:remaining]
            lines.append(f"{'用户' if item.role == 'buyer' else '客服'}：{content}")
            used += len(lines[-1])
        if lines:
            tail_text = f"[更早对话摘要] {'；'.join(lines)}"[:tail_max_chars]
    newest_first = []
    for item, content in window_rows:
        newest_first.append(
            {
                "role": "user" if item.role == "buyer" else "assistant",
                "source_role": item.role,
                "content": content,
            }
        )
    history = list(reversed(newest_first))
    if tail_text:
        history.insert(
            0,
            {
                "role": "assistant",
                "source_role": "summary",
                "content": tail_text,
            },
        )
    return history
