"""跨会话关怀检索与客户偏好读写。

设计边界（系统总体设计 §14）：
- 客户记忆仅限经授权的语言、地区、最近产品偏好；180 天滑动 TTL，可查看可撤回。
- 关怀事实只来自持久化业务记录（service_task、服务终态、转人工状态），不建画像。
- 推断性情绪、投诉倾向、诊断假设不得固化；本模块不读取情绪历史。
"""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.domain import TERMINAL
from app.db import CustomerPreference, Service, Task, now

PREFERENCE_KEYS = ("language", "region", "recent_product")
PREFERENCE_TTL = timedelta(days=180)
OPEN_TASKS_LIMIT = 3
RECENT_RESOLUTIONS_LIMIT = 2
RECENT_RESOLUTIONS_WINDOW = timedelta(days=14)
FOLLOW_UPS_LIMIT = 2
FOLLOW_UPS_WINDOW = timedelta(days=7)
CARE_CARD_MAX_CHARS = 1200


def active_preferences(db: Session, owner: str, refresh: bool = True) -> dict[str, dict]:
    """读取未撤回、未过期的偏好；读取即滑动续期（仅在 refresh 时落库）。"""
    rows = db.scalars(
        select(CustomerPreference).where(
            CustomerPreference.owner == owner,
            CustomerPreference.key.in_(PREFERENCE_KEYS),
            CustomerPreference.revoked.is_(False),
        )
    )
    current = now()
    active: dict[str, dict] = {}
    for item in rows:
        if item.expires_at <= current:
            continue
        if refresh:
            item.last_access_at = current
            item.expires_at = current + PREFERENCE_TTL
        active[item.key] = item.value
    return active


def upsert_preference(
    db: Session, owner: str, key: str, value: dict, source_ref: str | None
) -> CustomerPreference:
    current = now()
    item = db.scalar(
        select(CustomerPreference).where(
            CustomerPreference.owner == owner, CustomerPreference.key == key
        )
    )
    if item:
        item.value = value
        item.revoked = False
        item.consent_at = current
        item.last_access_at = current
        item.expires_at = current + PREFERENCE_TTL
        if source_ref:
            item.source_ref = source_ref
        item.version += 1
        return item
    item = CustomerPreference(
        owner=owner,
        key=key,
        value=value,
        source_ref=source_ref,
        consent_at=current,
        last_access_at=current,
        expires_at=current + PREFERENCE_TTL,
    )
    db.add(item)
    return item


def revoke_preference(db: Session, owner: str, key: str) -> bool:
    """撤回偏好：行保留可审计，标记 revoked 后不再返回。"""
    item = db.scalar(
        select(CustomerPreference).where(
            CustomerPreference.owner == owner, CustomerPreference.key == key
        )
    )
    if not item or item.revoked:
        return False
    item.revoked = True
    item.version += 1
    return True


def build_care_card(
    db: Session, owner: str, exclude_session_id: str | None = None
) -> dict:
    """从业务记录构建会话启动关怀卡：未闭合任务、近期办结、转人工跟进、偏好。"""
    current = now()

    def owned_services(*conditions):
        query = select(Service).where(Service.owner == owner, *conditions)
        if exclude_session_id:
            query = query.where(Service.id != exclude_session_id)
        return query

    open_tasks: list[dict] = []
    for task, service in db.execute(
        select(Task, Service)
        .join(Service, Task.session_id == Service.id)
        .where(
            Service.owner == owner,
            Service.status != "closed",
            Task.origin == "agent",
            Task.status.not_in(TERMINAL),
            *( [Service.id != exclude_session_id] if exclude_session_id else [] ),
        )
        .order_by(Task.created_at.desc())
        .limit(OPEN_TASKS_LIMIT)
    ):
        open_tasks.append(
            {
                "service_ref": service.service_ref,
                "title": task.title[:80],
                "kind": task.kind,
                "status": task.status,
                "created_at": task.created_at.isoformat(),
            }
        )

    recent_resolutions: list[dict] = []
    resolution_cutoff = current - RECENT_RESOLUTIONS_WINDOW
    for task, service in db.execute(
        select(Task, Service)
        .join(Service, Task.session_id == Service.id)
        .where(
            Service.owner == owner,
            Task.status.in_(TERMINAL),
            Service.updated_at >= resolution_cutoff,
            *( [Service.id != exclude_session_id] if exclude_session_id else [] ),
        )
        .order_by(Service.updated_at.desc())
        .limit(RECENT_RESOLUTIONS_LIMIT)
    ):
        recent_resolutions.append(
            {
                "service_ref": service.service_ref,
                "title": task.title[:80],
                "kind": task.kind,
                "status": task.status,
                "created_at": task.created_at.isoformat(),
            }
        )

    follow_ups: list[dict] = []
    follow_up_cutoff = current - FOLLOW_UPS_WINDOW
    for service in db.scalars(
        owned_services(
            Service.status != "closed",
            Service.handoff.is_(True),
            Service.handoff_status.not_in(("none", "cancelled", "released")),
            Service.updated_at >= follow_up_cutoff,
        ).order_by(Service.updated_at.desc()).limit(FOLLOW_UPS_LIMIT)
    ):
        follow_ups.append(
            {
                "service_ref": service.service_ref,
                "title": service.title[:80],
                "handoff_status": service.handoff_status,
                "updated_at": service.updated_at.isoformat(),
            }
        )

    return {
        "open_tasks": open_tasks,
        "recent_resolutions": recent_resolutions,
        "follow_ups": follow_ups,
        "preferences": active_preferences(db, owner),
        "built_at": current.isoformat(),
    }


def care_card_greeting(card: dict | None, locale: str = "zh") -> str | None:
    """从关怀卡生成一句锚定业务事实的开场关怀语；无内容时返回 None。"""
    if not card:
        return None
    follow_up = next(iter(card.get("follow_ups") or []), None)
    if follow_up:
        return (
            f"Welcome back. Your previous request \"{follow_up['title']}\" is with our "
            "colleagues; I can check the progress or help with a new issue."
            if locale == "en"
            else f"欢迎回来。您之前反馈的“{follow_up['title']}”正在由工作人员跟进，"
            "我可以帮您看看进展，也可以直接处理新问题。"
        )
    open_task = next(iter(card.get("open_tasks") or []), None)
    if open_task:
        return (
            f"Welcome back. Your previous request \"{open_task['title']}\" is still open. "
            "Want me to continue with it?"
            if locale == "en"
            else f"欢迎回来。您上次反馈的“{open_task['title']}”还在处理中，需要我帮您继续跟进吗？"
        )
    resolution = next(iter(card.get("recent_resolutions") or []), None)
    if resolution:
        return (
            "Welcome back. Has the issue we handled last time stayed resolved? "
            "Tell me if anything came back."
            if locale == "en"
            else "欢迎回来。上次帮您处理的问题没有再出现吧？有任何情况随时告诉我。"
        )
    return None
