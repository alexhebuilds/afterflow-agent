"""Stable, varied acknowledgements for emotion-aware customer replies."""

import hashlib

ACKNOWLEDGEMENT_VARIANTS = {
    "zh": {
        "dissatisfied": (
            "我理解这次体验让您不满意，我先接着当前记录处理。",
            "前面的体验没有达到您的预期，我现在继续把问题处理下去。",
            "这次给您带来了不好的体验，我先把当前问题接住并往下解决。",
            "您的不满我已经了解，接下来我会聚焦当前最需要处理的事项。",
        ),
        "enraged": (
            "这次确实给您添麻烦了，我先直接处理当前最关键的一步。",
            "我理解这个情况让人很恼火，我现在先推进最关键的处理。",
            "问题发展到这一步确实让人难以接受，我先直接处理眼前事项。",
            "这次处理给您造成了很大困扰，我会先把最紧要的问题接下来。",
        ),
        "urgent": (
            "我看到您比较着急，我先优先处理当前可执行的一步。",
            "我了解这件事比较紧急，先从现在能推进的事项开始处理。",
            "您的时间要求我已注意到，我先处理眼前可执行的部分。",
        ),
    },
    "en": {
        "dissatisfied": (
            "I understand that this experience has been disappointing. ",
            "This experience has not met your expectations. I will keep the current issue moving. ",
            "I am sorry this has been a poor experience. I will focus on the issue now. ",
            "I understand your dissatisfaction and will concentrate on the next useful step. ",
        ),
        "enraged": (
            "This has caused unacceptable frustration. I will focus on the fastest next step. ",
            "I understand why this is so frustrating. I will address the urgent point first. ",
            "It should not have reached this point. I will take up the immediate issue now. ",
            "This has caused significant disruption. I will focus on the key action first. ",
        ),
        "urgent": (
            "I can see this is urgent. I will prioritize the next actionable step. ",
            "I understand this is time-sensitive. I will start with what can be advanced now. ",
            "I have noted the urgency and will focus on the immediate actionable item. ",
        ),
    },
}


def acknowledgement_for(level: str, urgency: str, state: dict, locale: str) -> str | None:
    """Select a deterministic variant per source message."""
    language = "en" if locale == "en" else "zh"
    variants = ACKNOWLEDGEMENT_VARIANTS[language]
    key = (
        level
        if level in {"dissatisfied", "enraged"}
        else ("urgent" if urgency in {"high", "critical"} else None)
    )
    if not key:
        return None
    history = state.get("history") or []
    source_message_id = history[-1].get("source_message_id", "") if history else ""
    seed = source_message_id or str(state.get("turn", 0))
    index = int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8], 16)
    return variants[key][index % len(variants[key])]
