"""Deterministic emotion signals, turn transitions and bounded response policy."""

import re
import unicodedata

from app.agent.schemas import (
    EmotionAssessment,
    EmotionDimensions,
    EmotionLevel,
    EmotionState,
    EmotionStrategy,
)

CLASSIFIER_VERSION = "emotion-rules.zh-en.v2"
SEVERITY = {
    "neutral": 0,
    "dissatisfied": 1,
    "enraged": 2,
    "complaint_risk": 3,
}
TONE_BY_LEVEL = {
    "neutral": "neutral",
    "dissatisfied": "frustrated",
    "enraged": "angry",
    "complaint_risk": "at_risk",
}
LEVEL_BY_TONE = {value: key for key, value in TONE_BY_LEVEL.items()}

COMPLAINT_PATTERNS = (
    r"12315|12345|消费者协会|消协|市场监管|工商(?:局)?",
    r"投诉|举报|平台介入|黑猫投诉|chargeback",
    r"起诉|法院|律师|法务|诉讼|仲裁|legal action|lawsuit|lawyer",
    r"媒体|记者|曝光|发到网上|发到微博|发到抖音|上热搜|publicly expose",
)
RAGE_PATTERNS = (
    r"垃圾|骗子|坑人|滚开|给我滚|滚蛋|他妈|混蛋|废物|气死|恶心",
    r"太离谱|离谱至极|荒唐|太过分|无法接受|忍无可忍|极差",
    r"居然.{0,20}(?:收费|拒绝|不管)|什么售后|强行敷衍|纯属虚假",
    r"无故拒收|假一赔三|全额退款.{0,8}补偿",
    r"一天.{0,10}没人回复|售后效率.{0,8}太差",
    r"维修回来又坏|同样的问题反复出现|只补偿.{0,16}太敷衍",
    r"退货.{0,16}拒收.{0,24}开箱视频",
    r"维修.{0,12}新增划痕|维修.{0,24}配件不见",
    r"全新的怎么会这样.{0,16}要求处理",
    r"\b(?:fuck|fucking|shit|scam|scammer|ridiculous|outrageous|furious)\b",
)
DISSATISFACTION_PATTERNS = (
    r"(?:^|[，。！!])(?:我|真的|非常|很)?不满意|很失望|太失望",
    r"体验(?:很|太)?差|体验极差",
    r"轻微不满|不友好|什么效率|效率(?:也)?太差|售后(?:也)?太差",
    r"到底什么情况|到底怎么回事|怎么会这样|根本接不到人工",
    r"没人理|没有人理|不正面回答|一直推诿|敷衍|被耍",
    r"宣传.{0,24}(?:不一样|没有|骗人)|被骗了|虚假宣传",
    r"又坏了|同样的问题反复出现|老是出问题|总是出问题|受不了|无语",
    r"噪音也太大|色差(?:很|太)?明显|体验不好|包装破损严重",
    r"根本没收到|质量太差|赠品质量太差|说明书太简单",
    r"物流卡.{0,8}[四4]天|睡眠模式.{0,18}(?:噪音|嗡嗡)",
    r"赠品.{0,12}(?:破损|坏了)|拖布配件.{0,12}破损",
    r"收到.{0,18}型号.{0,16}不一致|礼盒装.{0,18}普通包装",
    r"预售.{0,16}延迟发货|快递.{0,16}外包装弄丢",
    r"检测说.{0,12}人为|价保.{0,24}赠品不算",
    r"一起发.{0,16}只收到一|底盘有划痕.{0,24}别人退过",
    r"邻居都来敲门|面板上有一道明显划痕",
    r"忘记勾选赠品|箱子完整.{0,16}明显是漏发",
    r"\b(?:dissatisfied|disappointed|unacceptable service|poor service|fed up)\b",
    r"(?:真|可真|还真)(?:棒|好|专业).{0,20}(?:又坏|没人|不回|推诿|敷衍|拖延)",
    r"呵呵.{0,20}(?:售后|服务|又坏|没人理|不回复|推诿|敷衍)",
)
HIGH_URGENCY_PATTERNS = (
    r"紧急|加急|立刻|马上|赶紧|急用|十万火急",
    r"必须(?:今天|明天|现在)|今天必须|明天必须|来不及",
    r"等着用|耽误(?:使用|工作|开店)|怕收不到|优先安排",
    r"\b(?:urgent|asap|immediately|right now|time-sensitive)\b",
)
MEDIUM_URGENCY_PATTERNS = (
    r"尽快|尽早|比较急|有点急|着急|麻烦催",
    r"\b(?:soon|quickly|in a hurry)\b",
)
SAFETY_PATTERNS = (
    r"冒烟|起火|触电|漏电|烧焦|焦糊味|电源线破皮|铜丝",
    r"\b(?:smoke|fire|electric shock|burning smell|exposed wire)\b",
)
NEGATED_EMOTION = re.compile(
    r"(?:不|没|没有|并不|不是|not|never)\s*(?:生气|不满|投诉|angry|dissatisfied)",
    re.I,
)
NEGATED_COMPLAINT = re.compile(
    r"(?:不|没|没有|并不|不是|无意|不会|不准备|不打算)\s*"
    r"(?:想|要|会|准备|打算|考虑)?\s*"
    r"(?:去|向|找)?\s*"
    r"(?:投诉|举报|起诉|曝光|找律师|找媒体|chargeback|legal action|lawsuit)",
    re.I,
)
INFORMATIONAL_COMPLAINT = re.compile(
    r"(?:12315\s*)?(?:投诉|举报|起诉|仲裁|消费者协会|12315)"
    r"(?:的)?(?:流程|渠道|入口|电话|材料|条件|是什么意思|是什么|怎么走|如何查询)",
    re.I,
)


def _normalize(content: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", content).casefold().split())


def _matches(text: str, patterns: tuple[str, ...]) -> list[str]:
    evidence = []
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            evidence.append(match.group(0)[:80])
    return evidence


def assess_emotion(content: str, *, safety: bool = False) -> EmotionAssessment:
    """Classify the current utterance without carrying stale emotion across turns."""
    text = _normalize(content)
    # Explicitly negated or purely informational mentions are not escalation intent.
    complaint_text = NEGATED_COMPLAINT.sub(lambda match: " " * len(match.group(0)), text)
    if INFORMATIONAL_COMPLAINT.search(complaint_text) and not re.search(
        r"(?:我要|我会|我准备|我打算|否则|再不.{0,12}就|已经)\s*"
        r"(?:去|向)?\s*(?:投诉|举报|起诉|曝光)",
        complaint_text,
        re.I,
    ):
        complaint_text = INFORMATIONAL_COMPLAINT.sub(
            lambda match: " " * len(match.group(0)), complaint_text
        )
    complaint = _matches(complaint_text, COMPLAINT_PATTERNS)
    rage = _matches(text, RAGE_PATTERNS)
    dissatisfied = _matches(text, DISSATISFACTION_PATTERNS)
    negated = bool(NEGATED_EMOTION.search(text))
    if negated and not complaint and not rage:
        dissatisfied = []

    labels = []
    if dissatisfied:
        labels.append("dissatisfaction")
    if rage:
        labels.append("rage")
    if complaint:
        labels.append("complaint_risk")

    level: EmotionLevel = "neutral"
    if dissatisfied:
        level = "dissatisfied"
    if rage:
        level = "enraged"
    if complaint:
        level = "complaint_risk"

    safety_hits = _matches(text, SAFETY_PATTERNS)
    high_urgency = _matches(text, HIGH_URGENCY_PATTERNS)
    medium_urgency = _matches(text, MEDIUM_URGENCY_PATTERNS)
    urgency = "critical" if safety or safety_hits else "high" if high_urgency else (
        "medium" if medium_urgency else "normal"
    )
    evidence = list(dict.fromkeys([*complaint, *rage, *dissatisfied, *safety_hits,
                                   *high_urgency, *medium_urgency]))
    return EmotionAssessment(
        level=level,
        dimensions=EmotionDimensions(
            dissatisfaction_bps=10000 if dissatisfied else 0,
            rage_bps=10000 if rage else 0,
            complaint_risk_bps=10000 if complaint else 0,
        ),
        labels=labels,
        urgency=urgency,
        evidence=evidence[:12],
        classifier_version=CLASSIFIER_VERSION,
    )


def merge_model_tone(
    assessment: EmotionAssessment,
    model_tone: str,
) -> EmotionAssessment:
    """Use a model signal only when deterministic high-risk signals did not fire."""
    if assessment.level != "neutral" or model_tone not in LEVEL_BY_TONE:
        return assessment
    model_level = LEVEL_BY_TONE[model_tone]
    if model_level == "neutral":
        return assessment
    labels = {
        "dissatisfied": ["dissatisfaction"],
        "enraged": ["rage"],
        "complaint_risk": ["complaint_risk"],
    }[model_level]
    dimensions = EmotionDimensions(
        dissatisfaction_bps=5000 if model_level == "dissatisfied" else 0,
        rage_bps=5000 if model_level == "enraged" else 0,
        complaint_risk_bps=5000 if model_level == "complaint_risk" else 0,
    )
    return assessment.model_copy(
        update={
            "level": model_level,
            "labels": labels,
            "dimensions": dimensions,
            "evidence": ["model_semantic_signal"],
        }
    )


def strategy_for(assessment: EmotionAssessment) -> EmotionStrategy:
    if assessment.level == "complaint_risk":
        return EmotionStrategy(
            code="escalation_alert",
            response_priority=100,
            queue_priority=100,
            max_clarification_questions=0,
            handoff_required=True,
        )
    if assessment.level == "enraged":
        return EmotionStrategy(
            code="rapid_resolution",
            response_priority=90,
            queue_priority=85 if assessment.urgency != "critical" else 95,
            max_clarification_questions=1,
        )
    if assessment.level == "dissatisfied":
        return EmotionStrategy(
            code="comfort_first",
            response_priority=70,
            queue_priority=65 if assessment.urgency in {"high", "critical"} else 55,
            max_clarification_questions=1,
        )
    urgency_priority = {
        "normal": 20,
        "medium": 40,
        "high": 60,
        "critical": 95,
    }[assessment.urgency]
    return EmotionStrategy(
        code="standard",
        response_priority=urgency_priority,
        queue_priority=urgency_priority,
        max_clarification_questions=2,
    )


def advance_emotion_state(
    previous: dict | None,
    assessment: EmotionAssessment,
    source_message_id: str,
) -> EmotionState:
    prior_level = None
    prior_turn = 0
    history = []
    if previous:
        prior_level = previous.get("assessment", {}).get("level")
        prior_turn = int(previous.get("turn", 0))
        history = list(previous.get("history", []))
    if prior_level is None:
        transition = "initial"
    elif SEVERITY[assessment.level] > SEVERITY[prior_level]:
        transition = "escalated"
    elif SEVERITY[assessment.level] < SEVERITY[prior_level]:
        transition = "deescalated"
    else:
        transition = "steady"
    turn = prior_turn + 1
    history.append(
        {
            "turn": turn,
            "source_message_id": source_message_id,
            "level": assessment.level,
            "urgency": assessment.urgency,
            "transition": transition,
            "strategy": strategy_for(assessment).code,
        }
    )
    return EmotionState(
        assessment=assessment,
        previous_level=prior_level,
        transition=transition,
        strategy=strategy_for(assessment),
        turn=turn,
        effective_turn=turn,
        adjustment_lag_turns=0,
        history=history[-50:],
    )


def tone_for(level: EmotionLevel) -> str:
    return TONE_BY_LEVEL[level]


def apply_response_strategy(content: str, state: dict, locale: str) -> str:
    """Add one bounded acknowledgement while preserving the domain decision text."""
    assessment = state.get("assessment", {})
    strategy = state.get("strategy", {})
    level = assessment.get("level", "neutral")
    urgency = assessment.get("urgency", "normal")
    if strategy.get("code") == "escalation_alert":
        return content
    if locale == "en":
        prefix = {
            "dissatisfied": "I understand that this experience has been disappointing.",
            "enraged": (
                "This has caused unacceptable frustration. "
                "I will focus on the fastest next step."
            ),
        }.get(level)
        if not prefix and urgency in {"high", "critical"}:
            prefix = "I can see this is urgent. I will prioritize the next actionable step."
    else:
        prefix = {
            "dissatisfied": "我理解这次体验让您不满意，我先接着当前记录处理。",
            "enraged": "这次确实给您添麻烦了，我先直接处理当前最关键的一步。",
        }.get(level)
        if not prefix and urgency in {"high", "critical"}:
            prefix = "我看到您比较着急，我先优先处理当前可执行的一步。"
    if not prefix or content.startswith(prefix):
        return content
    return f"{prefix}{content}"
