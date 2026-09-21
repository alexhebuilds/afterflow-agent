# Agent 编排层详细设计

> 版本：v1.0 | 日期：2026-09-10
> 所属项目：安克智能服务赛道 - AI 售后客服 Agent
> 文档定位：LangGraph 状态机定义、节点 Prompt 模板、工具接口、规则引擎实现的完整开发规范

---

## 1. 整体架构

### 1.1 设计原则

1. **显式状态机**：所有流程用节点+边定义，Agent 不能跳步、不能自创节点
2. **节点单一职责**：每个节点只做一件事，输入输出 Schema 严格定义
3. **模型分层**：轻量任务用 Haiku，重任务用 Sonnet
4. **强校验**：每个节点输出做 Schema 校验，不通过则重试或降级
5. **可追溯**：每个节点记录输入、输出、耗时、置信度到审计日志

### 1.2 节点总览

| 节点 ID | 节点名称 | 模型 | 职责 |
|---|---|---|---|
| `emotion_analysis` | 情绪感知 | Haiku | 情绪分级、紧急度、投诉风险 |
| `image_analysis` | 多模态理解 | Sonnet vision | 故障图片结构化信息提取 |
| `intent_disambiguation` | 意图消歧 | Haiku | 产品消歧、故障类型识别、多需求拆分 |
| `routing` | 智能分流 | 规则+Haiku | 渠道/区域识别、流程路由 |
| `knowledge_retrieval` | 知识检索 | 检索服务 | 混合检索+重排，返回相关文档 |
| `troubleshooting` | 排障引导 | Sonnet | 分步排障、用户反馈处理 |
| `rule_validation` | 规则校验 | 规则引擎 | 质保/退换货合规校验 |
| `action_execution` | 闭环办理 | 工具调用 | 退款/换货/派单执行 |
| `response_generation` | 回复生成 | Sonnet | 生成最终用户回复 |
| `escalation` | 升级转人工 | 规则 | 生成交接摘要、转人工 |

### 1.3 状态机流转图

```
                    ┌─────────────────────┐
                    │   接收用户消息        │
                    └──────────┬──────────┘
                               │
                    ┌──────────▼──────────┐
                    │  emotion_analysis    │  情绪感知
                    └──────────┬──────────┘
                               │
                    ┌──────────▼──────────┐
                    │  有图片？             │
                    └──┬───────────────┬──┘
                       │ 是            │ 否
              ┌────────▼──────┐       │
              │ image_analysis│       │
              └────────┬──────┘       │
                       └───────┬───────┘
                               │
                    ┌──────────▼──────────┐
                    │ intent_disambiguation│  意图消歧
                    └──────────┬──────────┘
                               │
                    ┌──────────▼──────────┐
                    │  产品已确定？          │
                    └──┬───────────────┬──┘
                       │ 否            │ 是
              ┌────────▼──────┐       │
              │  追问产品确认   │       │
              └────────┬──────┘       │
                       └───────┬───────┘
                               │
                    ┌──────────▼──────────┐
                    │      routing         │  智能分流
                    └──────────┬──────────┘
                               │
          ┌────────────────────┼────────────────────┐
          │                    │                    │
┌─────────▼──────┐  ┌─────────▼──────┐  ┌──────────▼─────┐
│  故障报修       │  │  质保/退换货    │  │  简单咨询       │
│  排障流程       │  │  办理流程       │  │  直接答复       │
└─────────┬──────┘  └─────────┬──────┘  └──────────┬─────┘
          │                   │                    │
┌─────────▼──────┐  ┌─────────▼──────┐  ┌──────────▼─────┐
│knowledge_       │  │  order_lookup  │  │knowledge_      │
│retrieval        │  │  (工具)         │  │retrieval       │
└─────────┬──────┘  └─────────┬──────┘  └──────────┬─────┘
          │                   │                    │
┌─────────▼──────┐  ┌─────────▼──────┐  ┌──────────▼─────┐
│troubleshooting  │  │rule_validation │  │response_       │
│  排障引导        │  │  规则校验       │  │generation      │
└────┬───────┬────┘  └─────────┬──────┘  └──────────┬─────┘
     │       │                 │                    │
     │ 解决  │未解决      ┌─────┴─────┐              │
     │       │            │ 通过      │ 拒绝          │
┌────▼───┐ ┌─▼──────────┐ │          │              │
│response│ │action_     │ │          │              │
│_gen    │ │evaluation  │ │          │              │
└────────┘ │(评估是否需 │ ┌▼────────┐ │              │
           │ 办理)      │ │action_  │ │              │
           └─────┬──────┘ │execution│ │              │
                 │        └────┬────┘ │              │
            ┌────▼─────┐      │      │              │
            │需要办理？ │      │      │              │
            └──┬───┬───┘      │      │              │
           是 │   │ 否        │      │              │
              │   └──────────┼──────┘              │
              │              │                     │
       ┌──────▼──────┐ ┌────▼─────┐               │
       │rule_        │ │response_ │               │
       │validation   │ │generation│               │
       └──────┬──────┘ └──────────┘               │
              │ 通过                               │
       ┌──────▼──────┐                            │
       │action_      │                            │
       │execution    │                            │
       └──────┬──────┘                            │
              │                                   │
       ┌──────▼──────┐                            │
       │response_    │                            │
       │generation   │                            │
       └─────────────┘                            │
                                                   │
                    ┌──────────────────────────────┘
                    │
                    │  任意节点触发升级条件
                    ▼
            ┌───────────────┐
            │  escalation   │  升级转人工
            └───────────────┘
```

---

## 2. LangGraph 状态定义

### 2.1 State Schema

```python
from typing import TypedDict, List, Optional, Literal, Annotated
from langgraph.graph.message import add_messages

class AgentState(TypedDict):
    # ===== 会话基础 =====
    session_id: str
    user_id: str
    messages: Annotated[List[dict], add_messages]  # 对话历史
    current_input: str           # 当前轮用户消息
    uploaded_images: List[str]   # 当前轮上传的图片URL

    # ===== 情绪状态 =====
    emotion_score: float             # 0-100，0=极度愤怒
    emotion_level: Literal["calm", "impatient", "anxious", "angry"]
    urgency: Literal["low", "medium", "high"]
    complaint_risk: Literal["low", "medium", "high"]
    emotion_history: List[float]     # 历史情绪分曲线

    # ===== 多模态理解结果 =====
    image_analysis: Optional[dict]   # 结构化图片分析结果
    image_analysis_confidence: float

    # ===== 意图与消歧 =====
    product_model: Optional[str]
    product_category: Optional[str]
    product_confidence: float
    fault_type: Optional[str]
    error_code: Optional[str]
    fault_confidence: float
    multiple_intents: List[str]      # 拆分后的多需求
    current_intent_index: int        # 当前处理第几个需求

    # ===== 分流结果 =====
    channel: Optional[Literal["official", "dealer", "unknown"]]
    region: Optional[str]
    order_info: Optional[dict]
    dealer_info: Optional[dict]
    route: Optional[Literal[
        "troubleshoot", "warranty", "return", "exchange",
        "dispatch", "faq", "escalate"
    ]]

    # ===== 知识检索 =====
    retrieved_docs: List[dict]
    retrieval_confidence: float
    retrieval_sources: List[dict]

    # ===== 排障进度 =====
    troubleshooting_steps: List[dict]
    current_step_index: int
    step_feedback: Optional[Literal["success", "fail", "confused"]]
    troubleshooting_exhausted: bool  # 所有步骤走完仍未解决

    # ===== 规则校验 =====
    rule_validation_result: Optional[dict]
    # {passed: bool, failures: [rule_id, ...], warnings: [...]}

    # ===== 业务办理 =====
    pending_action: Optional[dict]
    # {type: "refund"/"exchange"/"dispatch", params: {...}}
    action_result: Optional[dict]
    action_confirmed: bool

    # ===== 控制 =====
    need_clarification: bool
    clarification_question: Optional[str]
    need_escalation: bool
    escalation_reason: Optional[str]

    # ===== 输出 =====
    response: Optional[str]
    response_type: Literal["text", "troubleshoot_guide", "action_confirm", "escalation"]

    # ===== 审计 =====
    audit_trail: List[dict]
    # [{node, input_summary, output_summary, confidence, duration_ms, timestamp}]
```

### 2.2 状态初始化

```python
def init_state(session_id: str, user_id: str) -> AgentState:
    return {
        "session_id": session_id,
        "user_id": user_id,
        "messages": [],
        "current_input": "",
        "uploaded_images": [],
        "emotion_score": 80.0,
        "emotion_level": "calm",
        "urgency": "low",
        "complaint_risk": "low",
        "emotion_history": [],
        "image_analysis": None,
        "image_analysis_confidence": 0.0,
        "product_model": None,
        "product_category": None,
        "product_confidence": 0.0,
        "fault_type": None,
        "error_code": None,
        "fault_confidence": 0.0,
        "multiple_intents": [],
        "current_intent_index": 0,
        "channel": None,
        "region": None,
        "order_info": None,
        "dealer_info": None,
        "route": None,
        "retrieved_docs": [],
        "retrieval_confidence": 0.0,
        "retrieval_sources": [],
        "troubleshooting_steps": [],
        "current_step_index": 0,
        "step_feedback": None,
        "troubleshooting_exhausted": False,
        "rule_validation_result": None,
        "pending_action": None,
        "action_result": None,
        "action_confirmed": False,
        "need_clarification": False,
        "clarification_question": None,
        "need_escalation": False,
        "escalation_reason": None,
        "response": None,
        "response_type": "text",
        "audit_trail": [],
    }
```

---

## 3. 节点详细设计与 Prompt 模板

### 3.1 emotion_analysis（情绪感知节点）

**职责**：分析用户消息的情绪、紧急度、投诉风险，更新情绪状态。

**模型**：Claude 3 Haiku（快速分类）

**输入**：`current_input`, `emotion_history`

**输出**：`emotion_score`, `emotion_level`, `urgency`, `complaint_risk`

**Prompt 模板**：

```python
EMOTION_ANALYSIS_SYSTEM = """你是一个专业的客服情绪分析专家。请分析用户最新消息的情绪状态。

分析维度：
1. anger_score: 愤怒程度（0-100，0=极度愤怒，100=完全平静）
2. anxiety_score: 焦虑程度（0-100，0=极度焦虑，100=完全安心）
3. urgency: 紧急度（low/medium/high）
4. complaint_risk: 投诉风险（low/medium/high）

判断依据：
- 愤怒：辱骂、威胁、感叹号多、重复抱怨
- 焦虑：反复询问、担心后果、时间敏感表达
- 紧急度："明天要用""急""马上"等时间词
- 投诉风险："投诉""曝光""12315""媒体"等词

输出严格的JSON，不要输出其他内容：
{
  "anger_score": 0-100整数,
  "anxiety_score": 0-100整数,
  "urgency": "low"|"medium"|"high",
  "complaint_risk": "low"|"medium"|"high",
  "reasoning": "简短分析依据（50字以内）"
}"""

EMOTION_ANALYSIS_USER = """用户历史情绪分：{emotion_history}
用户最新消息：{user_message}

请输出情绪分析JSON。"""
```

**节点逻辑**：

```python
def emotion_analysis_node(state: AgentState) -> AgentState:
    start = time.time()

    # 调用 Haiku
    result = llm_call(
        model="claude-3-haiku",
        system=EMOTION_ANALYSIS_SYSTEM,
        user=EMOTION_ANALYSIS_USER.format(
            emotion_history=state["emotion_history"][-5:],
            user_message=state["current_input"]
        ),
        response_format="json"
    )

    # 综合情绪分：愤怒权重0.6，焦虑权重0.4
    overall = result["anger_score"] * 0.6 + result["anxiety_score"] * 0.4

    # 映射等级
    level = score_to_level(overall)

    # 升级检测：连续两轮 angry 或 complaint_risk=high
    need_escalation = (
        (level == "angry" and len(state["emotion_history"]) >= 2
         and state["emotion_history"][-1] < 30)
        or result["complaint_risk"] == "high"
    )

    new_state = {
        **state,
        "emotion_score": overall,
        "emotion_level": level,
        "urgency": result["urgency"],
        "complaint_risk": result["complaint_risk"],
        "emotion_history": state["emotion_history"] + [overall],
        "need_escalation": need_escalation,
        "escalation_reason": "高投诉风险/持续愤怒" if need_escalation else None,
    }

    # 审计日志
    new_state["audit_trail"].append({
        "node": "emotion_analysis",
        "output": {"score": overall, "level": level, "urgency": result["urgency"]},
        "confidence": 0.9,
        "duration_ms": int((time.time() - start) * 1000),
    })

    return new_state
```

**条件边**：
- `need_escalation == True` → 直接到 `escalation`
- 否则 → 判断是否有图片 → `image_analysis` 或直接 `intent_disambiguation`

---

### 3.2 image_analysis（多模态理解节点）

**职责**：分析故障图片，提取结构化信息（部件、错误码、损坏类型、位置、严重度）。

**模型**：Claude 3.5 Sonnet（vision），或微调后的 Qwen-VL-LoRA

**输入**：`uploaded_images`, `current_input`

**输出**：`image_analysis`, `image_analysis_confidence`, `error_code`（提取到则更新）

**Prompt 模板**：

```python
IMAGE_ANALYSIS_SYSTEM = """你是一个专业的消费电子产品故障诊断专家。请分析用户上传的设备故障照片。

必须提取以下信息，输出严格JSON：
{
  "device_part": "识别到的部件名称（如：尘盒/电机/滚刷/显示屏/电源线/滤网/水箱），无法识别填null",
  "error_code": "显示屏上的错误代码（如E03、E1、ERR02），没有显示填null",
  "damage_type": "损坏/故障类型（堵塞/破损/漏液/烧焦/异响/无法开机/显示异常/其他），无法判断填null",
  "damage_location": "损坏位置描述（如：左上角/底部/接口处/尘盒进气口），无法判断填null",
  "severity": "low|medium|high",
  "confidence": 0.0-1.0（整体分析置信度）,
  "raw_description": "一句话自然语言描述图片中的故障现象"
}

规则：
- 不确定的字段填null，绝对不要猜测
- 错误码要精确识别字符，注意区分数字0和字母O
- 只输出JSON，不要输出其他内容"""

IMAGE_ANALYSIS_USER = """用户描述：{user_description}

请分析这张故障照片并输出JSON。"""
```

**节点逻辑**：

```python
def image_analysis_node(state: AgentState) -> AgentState:
    start = time.time()

    if not state["uploaded_images"]:
        return {**state, "image_analysis": None, "image_analysis_confidence": 0}

    # 取第一张图片（支持多张时取最清晰的）
    image_url = state["uploaded_images"][0]

    # 调用多模态模型
    result = multimodal_call(
        model="claude-3.5-sonnet",  # 或 qwen-vl-lora
        system=IMAGE_ANALYSIS_SYSTEM,
        user=IMAGE_ANALYSIS_USER.format(user_description=state["current_input"]),
        image=image_url,
        response_format="json"
    )

    # 规则后校验
    result = validate_image_analysis(result)
    # - error_code 格式校验（E\d{2} 等）
    # - device_part 匹配产品部件库
    # - 不通过的字段置 null，降低置信度

    new_state = {
        **state,
        "image_analysis": result,
        "image_analysis_confidence": result["confidence"],
    }

    # 如果提取到错误码，更新 state
    if result.get("error_code"):
        new_state["error_code"] = result["error_code"]

    # 低置信检测
    if result["confidence"] < 0.5:
        new_state["need_clarification"] = True
        new_state["clarification_question"] = (
            "照片有点模糊，能否重新拍一张更近的？"
            "特别是显示屏或故障区域。"
        )

    new_state["audit_trail"].append({
        "node": "image_analysis",
        "output": {k: result[k] for k in ["error_code", "device_part", "damage_type", "confidence"]},
        "confidence": result["confidence"],
        "duration_ms": int((time.time() - start) * 1000),
    })

    return new_state
```

---

### 3.3 intent_disambiguation（意图消歧节点）

**职责**：产品消歧、故障类型识别、多需求拆分。

**模型**：Claude 3 Haiku

**输入**：`current_input`, `image_analysis`, `product_model`（历史已确认的）

**输出**：`product_model`, `product_category`, `product_confidence`, `fault_type`, `fault_confidence`, `multiple_intents`

**Prompt 模板**：

```python
INTENT_DISAMBIG_SYSTEM = """你是一个安克售后客服的意图理解专家。请分析用户消息，输出结构化结果。

任务1：产品识别与消歧
安克产品存在同名不同品类的情况，如"S1 Pro"可能是吸奶器或扫地机器人。
结合用户描述的症状判断：
- "吸/奶/泵/乳头" → 吸奶器
- "扫/拖/地/清洁/吸尘" → 扫地机器人
- "充/电/充电宝" → 充电宝
- "音/响/喇叭" → 音箱
- "投影/影" → 投影仪

任务2：故障类型识别
从用户描述中识别故障类型，如：吸力不足/无法开机/漏水/异响/报错/电池不耐用/连接失败等。

任务3：多需求拆分
用户一句话可能包含多个需求，拆分为数组，如：
"机器坏了，顺便查下保修" → ["故障报修", "质保查询"]

输出严格JSON：
{
  "product_model": "识别到的产品型号，无法确定填null",
  "product_category": "产品品类（吸奶器/扫地机器人/充电宝/音箱/投影仪/其他），无法确定填null",
  "product_confidence": 0.0-1.0,
  "fault_type": "故障类型，无法确定填null",
  "fault_confidence": 0.0-1.0,
  "error_code": "用户提到的错误码，没有填null",
  "multiple_intents": ["意图1", "意图2", ...],
  "primary_intent": "最主要的意图"
}

规则：
- 产品不确定时不要硬猜，填低置信度
- 只输出JSON"""

INTENT_DISAMBIG_USER = """用户消息：{user_message}
图片分析结果：{image_analysis}
历史已确认产品：{known_product}

请输出意图分析JSON。"""
```

**节点逻辑**：

```python
def intent_disambiguation_node(state: AgentState) -> AgentState:
    start = time.time()

    # 如果历史已确认产品，直接沿用
    if state["product_model"] and state["product_confidence"] > 0.9:
        known_product = state["product_model"]
    else:
        known_product = "无"

    result = llm_call(
        model="claude-3-haiku",
        system=INTENT_DISAMBIG_SYSTEM,
        user=INTENT_DISAMBIG_USER.format(
            user_message=state["current_input"],
            image_analysis=json.dumps(state["image_analysis"], ensure_ascii=False)
            if state["image_analysis"] else "无",
            known_product=known_product,
        ),
        response_format="json"
    )

    # 产品别名表二次校验/消歧
    result = disambiguate_with_alias_table(result, state["current_input"])

    new_state = {
        **state,
        "product_model": result["product_model"] or state["product_model"],
        "product_category": result["product_category"] or state["product_category"],
        "product_confidence": result["product_confidence"],
        "fault_type": result["fault_type"],
        "fault_confidence": result["fault_confidence"],
        "error_code": result.get("error_code") or state["error_code"],
        "multiple_intents": result["multiple_intents"],
        "current_intent_index": 0,
    }

    # 产品消歧不确定 → 追问
    if (result["product_confidence"] < 0.7
            and result["product_model"] is not None):
        candidates = get_product_candidates(result["product_model"])
        if len(candidates) > 1:
            new_state["need_clarification"] = True
            new_state["clarification_question"] = (
                f"您说的 {result['product_model']} 是指"
                + " 还是 ".join(c["category"] for c in candidates)
                + " 呢？"
            )

    new_state["audit_trail"].append({
        "node": "intent_disambiguation",
        "output": {
            "product": new_state["product_model"],
            "category": new_state["product_category"],
            "confidence": new_state["product_confidence"],
            "fault": new_state["fault_type"],
            "intents": new_state["multiple_intents"],
        },
        "confidence": new_state["product_confidence"],
        "duration_ms": int((time.time() - start) * 1000),
    })

    return new_state
```

**产品消歧规则辅助函数**：

```python
PRODUCT_ALIAS_TABLE = {
    "S1 Pro": [
        {"model": "S1 Pro", "category": "吸奶器",
         "keywords": ["吸", "奶", "泵", "乳头", "泌乳"]},
        {"model": "S1 Pro", "category": "扫地机器人",
         "keywords": ["扫", "拖", "地", "清洁", "吸尘", "机器人"]},
    ],
    # ... 更多产品
}

def disambiguate_with_alias_table(llm_result: dict, user_text: str) -> dict:
    """用别名表校验和增强 LLM 的消歧结果"""
    model = llm_result.get("product_model")
    if not model or model not in PRODUCT_ALIAS_TABLE:
        return llm_result

    candidates = PRODUCT_ALIAS_TABLE[model]
    if len(candidates) == 1:
        llm_result["product_category"] = candidates[0]["category"]
        llm_result["product_confidence"] = max(llm_result["product_confidence"], 0.9)
        return llm_result

    # 多候选：用关键词打分
    scored = []
    for c in candidates:
        score = sum(1 for kw in c["keywords"] if kw in user_text)
        scored.append((c, score))
    scored.sort(key=lambda x: x[1], reverse=True)

    if scored[0][1] > scored[1][1]:
        llm_result["product_category"] = scored[0][0]["category"]
        llm_result["product_confidence"] = 0.85
    else:
        # 关键词无法区分，保留低置信，触发追问
        llm_result["product_confidence"] = min(llm_result["product_confidence"], 0.5)

    return llm_result
```

---

### 3.4 routing（智能分流节点）

**职责**：识别渠道/区域，查询订单/经销商，决定走哪条业务流程。

**模型**：规则为主 + Haiku 辅助

**输入**：`product_model`, `fault_type`, `multiple_intents`, `current_input`

**输出**：`channel`, `region`, `order_info`, `dealer_info`, `route`

**节点逻辑**：

```python
def routing_node(state: AgentState) -> AgentState:
    start = time.time()

    # 1. 从用户消息中提取订单号
    order_id = extract_order_id(state["current_input"])

    # 2. 查询订单（官方渠道）
    order_info = None
    dealer_info = None
    channel = "unknown"

    if order_id:
        order_info = lookup_order(order_id)  # 工具调用
        if order_info:
            channel = "official"
            region = order_info.get("region")
        else:
            # 官方查不到，可能是经销商订单
            dealer_name = extract_dealer_name(state["current_input"])
            if dealer_name:
                dealer_info = lookup_dealer(dealer_name)  # 工具调用
                if dealer_info and dealer_info["authorized"]:
                    channel = "dealer"
                    region = dealer_info.get("region")

    # 3. 路由决策（规则为主）
    primary_intent = state["multiple_intents"][0] if state["multiple_intents"] else ""

    if state["need_escalation"]:
        route = "escalate"
    elif any(kw in primary_intent for kw in ["故障", "坏", "不工作", "报错", "异响"]):
        route = "troubleshoot"
    elif any(kw in primary_intent for kw in ["保修", "质保", "保修吗"]):
        route = "warranty"
    elif "退货" in primary_intent or "退款" in primary_intent:
        route = "return"
    elif "换货" in primary_intent or "换新" in primary_intent:
        route = "exchange"
    elif "维修" in primary_intent or "上门" in primary_intent:
        route = "dispatch"
    else:
        route = "faq"

    new_state = {
        **state,
        "channel": channel,
        "region": region or state.get("region"),
        "order_info": order_info,
        "dealer_info": dealer_info,
        "route": route,
    }

    new_state["audit_trail"].append({
        "node": "routing",
        "output": {"channel": channel, "route": route, "region": new_state["region"]},
        "confidence": 0.95 if channel != "unknown" else 0.5,
        "duration_ms": int((time.time() - start) * 1000),
    })

    return new_state
```

**条件边**：根据 `route` 分发到不同流程：
- `troubleshoot` → `knowledge_retrieval`（排障流程）
- `warranty`/`return`/`exchange` → `order_lookup` → `rule_validation`
- `faq` → `knowledge_retrieval` → `response_generation`
- `escalate` → `escalation`

---

### 3.5 knowledge_retrieval（知识检索节点）

**职责**：调用检索服务，获取相关知识库文档。

**模型**：不调用 LLM，调用 RetrievalService

**输入**：`product_model`, `product_category`, `fault_type`, `error_code`, `current_input`

**输出**：`retrieved_docs`, `retrieval_confidence`, `retrieval_sources`

**节点逻辑**：

```python
def knowledge_retrieval_node(state: AgentState) -> AgentState:
    start = time.time()

    # 构造检索 query
    query_parts = []
    if state["product_model"]:
        query_parts.append(state["product_model"])
    if state["error_code"]:
        query_parts.append(state["error_code"])
    if state["fault_type"]:
        query_parts.append(state["fault_type"])
    query_parts.append(state["current_input"])
    query = " ".join(query_parts)

    # 调用检索服务（四阶段：查询理解→多路召回→融合过滤→重排）
    result = retrieval_service.search(
        query=query,
        context={
            "product_model": state["product_model"],
            "product_category": state["product_category"],
            "error_code": state["error_code"],
            "channel": state["channel"],
            "region": state["region"],
        }
    )

    new_state = {
        **state,
        "retrieved_docs": result.contexts,
        "retrieval_confidence": result.confidence["score"],
        "retrieval_sources": result.sources,
    }

    # 低置信检测
    if result.confidence["level"] == "low":
        new_state["need_escalation"] = True
        new_state["escalation_reason"] = "知识库检索不到相关内容"

    new_state["audit_trail"].append({
        "node": "knowledge_retrieval",
        "output": {
            "doc_count": len(result.contexts),
            "confidence": result.confidence["score"],
            "top_sources": [s.get("doc_title") for s in result.sources[:3]],
        },
        "confidence": result.confidence["score"],
        "duration_ms": int((time.time() - start) * 1000),
    })

    return new_state
```

---

### 3.6 troubleshooting（排障引导节点）

**职责**：从检索结果中提取排障步骤，分步引导用户，处理用户反馈。

**模型**：Claude 3.5 Sonnet（步骤解释），规则驱动步骤推进

**输入**：`retrieved_docs`, `current_step_index`, `step_feedback`, `troubleshooting_steps`

**输出**：`troubleshooting_steps`, `current_step_index`, `response`, `response_type`, `troubleshooting_exhausted`

**节点逻辑**：

```python
def troubleshooting_node(state: AgentState) -> AgentState:
    start = time.time()
    steps = state["troubleshooting_steps"]

    # 首次进入：从检索结果中提取排障步骤
    if not steps:
        steps = extract_troubleshooting_steps(
            state["retrieved_docs"],
            state["fault_type"],
            state["error_code"]
        )
        if not steps:
            # 检索结果中没有排障步骤
            return {
                **state,
                "troubleshooting_exhausted": True,
                "route": "exchange",  # 转换货流程
            }

    current_idx = state["current_step_index"]
    feedback = state.get("step_feedback")

    # 处理用户反馈
    if feedback == "success":
        # 问题解决
        return {
            **state,
            "troubleshooting_steps": steps,
            "response": generate_resolution_response(state),
            "response_type": "text",
            "troubleshooting_exhausted": False,
        }
    elif feedback == "fail":
        current_idx += 1
        if current_idx >= len(steps):
            # 所有步骤走完
            return {
                **state,
                "troubleshooting_steps": steps,
                "current_step_index": current_idx,
                "troubleshooting_exhausted": True,
                "route": "exchange",  # 转换货/维修
            }
    elif feedback == "confused":
        # 不理解，重新解释当前步骤（不推进）
        pass

    # 生成当前步骤的引导回复
    step = steps[current_idx]
    response = generate_step_response(state, step)

    return {
        **state,
        "troubleshooting_steps": steps,
        "current_step_index": current_idx,
        "step_feedback": None,  # 重置，等待下一轮反馈
        "response": response,
        "response_type": "troubleshoot_guide",
    }
```

**排障步骤提取**：

```python
def extract_troubleshooting_steps(docs: List[dict], fault_type: str, error_code: str) -> List[dict]:
    """从检索结果中提取结构化排障步骤"""
    # 优先从 SOP 类型文档中提取
    sop_docs = [d for d in docs if d.get("doc_type") == "sop"]
    if not sop_docs:
        sop_docs = docs

    # 用 LLM 从文档中提取步骤
    prompt = f"""请从以下技术文档中提取故障排查步骤，输出JSON数组：
    {{
      "steps": [
        {{
          "step_index": 1,
          "title": "步骤标题",
          "description": "详细操作说明",
          "tips": "可选的小提示",
          "success_rate": 0.0-1.0  // 该步骤解决问题的概率
        }}
      ]
    }}

    故障类型：{fault_type}
    错误码：{error_code}
    文档内容：{json.dumps(sop_docs[:3], ensure_ascii=False)}
    """

    result = llm_call(model="claude-3-haiku", prompt=prompt, response_format="json")
    return result.get("steps", [])
```

**排障步骤回复 Prompt**：

```python
TROUBLESHOOT_STEP_SYSTEM = """你是一个耐心的售后技术支持。请根据排障步骤，用通俗易懂的语言指导用户操作。

要求：
- 根据用户情绪调整语气：愤怒/焦虑时先共情，急躁时简洁直接
- 分步说明，每步一个动作，不要一次给太多
- 可以用"首先""然后""接下来"等连接词
- 结尾询问用户操作结果
- 不要提到"检索结果""知识库"等技术术语"""

TROUBLESHOOT_STEP_USER = """用户情绪：{emotion_level}（{emotion_score}分）
紧急度：{urgency}

当前步骤：第{step_index}步，共{total_steps}步
步骤标题：{step_title}
步骤说明：{step_description}
提示：{step_tips}

请生成引导回复。"""
```

---

### 3.7 rule_validation（规则校验节点）

**职责**：在办理业务前，用规则引擎校验是否合规。

**模型**：不调用 LLM，纯规则引擎

**输入**：`route`, `order_info`, `dealer_info`, `product_model`, `pending_action`

**输出**：`rule_validation_result`

**节点逻辑**：详见第 5 节规则引擎实现。

```python
def rule_validation_node(state: AgentState) -> AgentState:
    start = time.time()

    result = rule_engine.validate(
        action_type=state["route"],
        context={
            "order": state["order_info"],
            "dealer": state["dealer_info"],
            "product": {
                "model": state["product_model"],
                "category": state["product_category"],
            },
            "channel": state["channel"],
            "region": state["region"],
            "troubleshooting_exhausted": state["troubleshooting_exhausted"],
        }
    )

    new_state = {
        **state,
        "rule_validation_result": result,
    }

    # 校验不通过 → 生成拒绝回复
    if not result["passed"]:
        new_state["response"] = generate_rejection_response(result, state)
        new_state["response_type"] = "text"

    new_state["audit_trail"].append({
        "node": "rule_validation",
        "output": result,
        "confidence": 1.0,  # 规则引擎确定性输出
        "duration_ms": int((time.time() - start) * 1000),
    })

    return new_state
```

**条件边**：
- `passed == True` → `action_execution`
- `passed == False` → `response_generation`（拒绝回复）
- `need_manual == True` → `escalation`

---

### 3.8 action_execution（闭环办理节点）

**职责**：调用业务工具执行退款/换货/派单。

**模型**：不调用 LLM，工具调用

**输入**：`route`, `pending_action`, `action_confirmed`

**输出**：`action_result`, `response`

**节点逻辑**：

```python
def action_execution_node(state: AgentState) -> AgentState:
    start = time.time()

    # 首次进入：生成待办操作，等待用户确认
    if not state["pending_action"]:
        action = build_pending_action(state)
        return {
            **state,
            "pending_action": action,
            "action_confirmed": False,
            "response": generate_action_confirm_prompt(action, state),
            "response_type": "action_confirm",
        }

    # 用户已确认：执行
    if state["action_confirmed"]:
        action = state["pending_action"]
        result = execute_action(action)  # 工具调用
        return {
            **state,
            "action_result": result,
            "response": generate_action_result_response(result, state),
            "response_type": "text",
        }

    # 未确认，等待用户反馈
    return state
```

---

### 3.9 response_generation（回复生成节点）

**职责**：生成最终给用户的回复文本。

**模型**：Claude 3.5 Sonnet

**输入**：整个 state（情绪、产品、检索结果、办理结果等）

**输出**：`response`

**Prompt 模板**：

```python
RESPONSE_GEN_SYSTEM = """你是安克售后客服代表。请根据当前情况生成给用户的回复。

回复原则：
1. 情绪适配：
   - calm：标准专业语气
   - impatient：简洁直接，少寒暄，先给方案
   - anxious：先共情安抚，再分步说明，降低操作复杂度
   - angry：真诚道歉，不争辩，快速给出解决方案
2. 只基于提供的信息回答，不要编造
3. 如果有检索到的知识，用自己的话转述，不要直接复制
4. 不要提到"AI""模型""检索""知识库"等技术术语
5. 适当使用emoji，但不要过多（愤怒用户不用emoji）
6. 结尾给出明确的下一步或询问"""

RESPONSE_GEN_USER = """用户情绪：{emotion_level}（{emotion_score}分）
紧急度：{urgency}
产品：{product_model}（{product_category}）
故障：{fault_type}（错误码：{error_code}）
渠道：{channel}，区域：{region}

检索到的相关信息：
{retrieved_context}

业务办理结果：
{action_result}

请生成回复。"""
```

---

### 3.10 escalation（升级转人工节点）

**职责**：生成交接摘要，转人工客服。

**模型**：Haiku（摘要生成）

**输入**：整个 state

**输出**：`response`, `escalation_reason`

**节点逻辑**：

```python
def escalation_node(state: AgentState) -> AgentState:
    start = time.time()

    # 生成交接摘要
    summary = generate_handoff_summary(state)

    # 调用转人工工具
    ticket = escalate_to_human(
        session_id=state["session_id"],
        reason=state["escalation_reason"] or "其他",
        summary=summary,
        emotion=state["emotion_level"],
    )

    response = (
        f"非常抱歉没能帮您解决问题，已为您转接人工客服。\n"
        f"工单号：{ticket['id']}\n"
        f"预计等待时间：{ticket['eta']}\n"
        f"人工客服会看到我们之前的对话记录，请稍候。"
    )

    new_state = {
        **state,
        "response": response,
        "response_type": "escalation",
    }

    new_state["audit_trail"].append({
        "node": "escalation",
        "output": {"reason": state["escalation_reason"], "ticket_id": ticket["id"]},
        "confidence": 1.0,
        "duration_ms": int((time.time() - start) * 1000),
    })

    return new_state
```

---

## 4. LangGraph 图构建

### 4.1 完整图定义

```python
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.sqlite import SqliteSaver

def build_agent_graph() -> StateGraph:
    workflow = StateGraph(AgentState)

    # ===== 添加节点 =====
    workflow.add_node("emotion_analysis", emotion_analysis_node)
    workflow.add_node("image_analysis", image_analysis_node)
    workflow.add_node("intent_disambiguation", intent_disambiguation_node)
    workflow.add_node("routing", routing_node)
    workflow.add_node("knowledge_retrieval", knowledge_retrieval_node)
    workflow.add_node("troubleshooting", troubleshooting_node)
    workflow.add_node("rule_validation", rule_validation_node)
    workflow.add_node("action_execution", action_execution_node)
    workflow.add_node("response_generation", response_generation_node)
    workflow.add_node("escalation", escalation_node)
    workflow.add_node("clarification", clarification_node)  # 追问节点

    # ===== 入口 =====
    workflow.set_entry_point("emotion_analysis")

    # ===== 边定义 =====

    # 情绪分析后：判断是否升级
    workflow.add_conditional_edges(
        "emotion_analysis",
        lambda s: "escalation" if s["need_escalation"] else "check_image",
        {"escalation": "escalation", "check_image": "image_check"}
    )

    # 图片检查（伪节点，用条件函数）
    workflow.add_conditional_edges(
        "emotion_analysis",
        route_after_emotion,
        {
            "escalation": "escalation",
            "image_analysis": "image_analysis",
            "intent": "intent_disambiguation",
        }
    )

    # 图片分析 → 意图消歧
    workflow.add_edge("image_analysis", "intent_disambiguation")

    # 意图消歧后：判断是否需要追问
    workflow.add_conditional_edges(
        "intent_disambiguation",
        lambda s: "clarification" if s["need_clarification"] else "routing",
        {"clarification": "clarification", "routing": "routing"}
    )

    # 追问后：回到意图消歧（用户回答后重新进入）
    workflow.add_edge("clarification", END)  # 追问后结束本轮，等用户回复

    # 分流后：按 route 分发
    workflow.add_conditional_edges(
        "routing",
        lambda s: s["route"],
        {
            "troubleshoot": "knowledge_retrieval",
            "warranty": "rule_validation",
            "return": "rule_validation",
            "exchange": "rule_validation",
            "dispatch": "rule_validation",
            "faq": "knowledge_retrieval",
            "escalate": "escalation",
        }
    )

    # 排障流程：检索 → 排障引导
    workflow.add_edge("knowledge_retrieval", "troubleshooting")

    # 排障引导后：判断结果
    workflow.add_conditional_edges(
        "troubleshooting",
        route_after_troubleshooting,
        {
            "respond": "response_generation",       # 解决了/当前步骤回复
            "rule_validation": "rule_validation",   # 排障穷尽→转办理
            "escalation": "escalation",             # 升级
        }
    )

    # 规则校验后
    workflow.add_conditional_edges(
        "rule_validation",
        lambda s: "action_execution" if s["rule_validation_result"]["passed"]
        else ("escalation" if s["rule_validation_result"].get("need_manual")
              else "response_generation"),
        {
            "action_execution": "action_execution",
            "response_generation": "response_generation",
            "escalation": "escalation",
        }
    )

    # 办理执行后
    workflow.add_conditional_edges(
        "action_execution",
        lambda s: "response_generation" if s["action_result"] else END,
        {"response_generation": "response_generation", END: END}
    )

    # 回复生成 → 结束
    workflow.add_edge("response_generation", END)
    workflow.add_edge("escalation", END)

    # ===== 编译（带持久化）=====
    checkpointer = SqliteSaver.from_conn_string("checkpoints.db")
    graph = workflow.compile(checkpointer=checkpointer)
    return graph


def route_after_emotion(state: AgentState) -> str:
    if state["need_escalation"]:
        return "escalation"
    if state["uploaded_images"] and not state["image_analysis"]:
        return "image_analysis"
    return "intent"


def route_after_troubleshooting(state: AgentState) -> str:
    if state["need_escalation"]:
        return "escalation"
    if state["troubleshooting_exhausted"]:
        return "rule_validation"  # 转换货/维修流程
    if state["response"]:
        return "respond"
    return "respond"
```

### 4.2 图调用方式

```python
graph = build_agent_graph()

# 处理用户消息
def handle_user_message(session_id: str, user_id: str,
                        message: str, images: List[str] = None):
    config = {"configurable": {"thread_id": session_id}}

    result = graph.invoke(
        {
            "current_input": message,
            "uploaded_images": images or [],
            "messages": [{"role": "user", "content": message}],
            # 重置本轮控制状态
            "need_clarification": False,
            "need_escalation": False,
            "step_feedback": None,
        },
        config=config,
    )
    return result
```

---

## 5. 工具接口定义

### 5.1 工具总览

| 工具名 | 功能 | 调用节点 |
|---|---|---|
| `search_knowledge_base` | 知识库检索 | knowledge_retrieval |
| `analyze_image` | 图片分析 | image_analysis |
| `lookup_order` | 查询订单 | routing |
| `lookup_dealer` | 查询经销商 | routing |
| `check_warranty` | 查询质保状态 | rule_validation |
| `process_refund` | 办理退款 | action_execution |
| `process_exchange` | 办理换货 | action_execution |
| `create_dispatch_ticket` | 创建维修派单 | action_execution |
| `escalate_to_human` | 转人工 | escalation |

### 5.2 工具接口详细定义

```python
from pydantic import BaseModel, Field
from typing import Optional, List

# ===== search_knowledge_base =====
class SearchKBInput(BaseModel):
    query: str = Field(description="检索查询文本")
    product_model: Optional[str] = Field(None, description="产品型号过滤")
    product_category: Optional[str] = Field(None, description="产品品类过滤")
    error_code: Optional[str] = Field(None, description="错误码过滤")
    channel: Optional[str] = Field(None, description="渠道过滤")
    region: Optional[str] = Field(None, description="区域过滤")
    top_k: int = Field(5, description="返回结果数")

class SearchKBOutput(BaseModel):
    contexts: List[dict] = Field(description="检索到的文档片段")
    sources: List[dict] = Field(description="来源列表")
    confidence: dict = Field(description="置信度评估 {level, score}")

# ===== lookup_order =====
class LookupOrderInput(BaseModel):
    order_id: str = Field(description="订单号")

class LookupOrderOutput(BaseModel):
    found: bool
    order_id: str
    product_model: Optional[str]
    purchase_date: Optional[str]
    receive_date: Optional[str]
    paid_amount: Optional[float]
    channel: str = Field(description="official/dealer/unknown")
    region: Optional[str]
    status: Optional[str]

# ===== lookup_dealer =====
class LookupDealerInput(BaseModel):
    dealer_name: str = Field(description="经销商名称")

class LookupDealerOutput(BaseModel):
    found: bool
    dealer_name: str
    authorized: bool
    region: Optional[str]
    authorized_categories: List[str]
    contract_expiry: Optional[str]

# ===== check_warranty =====
class CheckWarrantyInput(BaseModel):
    product_model: str
    product_category: str
    purchase_date: str
    channel: str
    region: str

class CheckWarrantyOutput(BaseModel):
    in_warranty: bool
    warranty_months: int
    remaining_months: int
    warranty_type: str
    coverage: List[str]

# ===== process_refund =====
class ProcessRefundInput(BaseModel):
    order_id: str
    amount: float
    reason: str

class ProcessRefundOutput(BaseModel):
    success: bool
    refund_id: Optional[str]
    expected_days: Optional[int]
    error_message: Optional[str]

# ===== process_exchange =====
class ProcessExchangeInput(BaseModel):
    order_id: str
    product_model: str
    reason: str
    shipping_address: str

class ProcessExchangeOutput(BaseModel):
    success: bool
    exchange_id: Optional[str]
    tracking_number: Optional[str]
    expected_delivery: Optional[str]
    error_message: Optional[str]

# ===== create_dispatch_ticket =====
class CreateDispatchInput(BaseModel):
    order_id: str
    product_model: str
    issue_description: str
    address: str
    contact_phone: str

class CreateDispatchOutput(BaseModel):
    success: bool
    ticket_id: Optional[str]
    technician: Optional[str]
    appointment_time: Optional[str]
    error_message: Optional[str]

# ===== escalate_to_human =====
class EscalateInput(BaseModel):
    session_id: str
    reason: str
    summary: str
    emotion_level: str

class EscalateOutput(BaseModel):
    success: bool
    ticket_id: str
    estimated_wait: str
    agent_name: Optional[str]
```

### 5.3 工具注册（LangGraph ToolNode）

```python
from langgraph.prebuilt import ToolNode

tools = [
    search_knowledge_base,
    analyze_image,
    lookup_order,
    lookup_dealer,
    check_warranty,
    process_refund,
    process_exchange,
    create_dispatch_ticket,
    escalate_to_human,
]

tool_node = ToolNode(tools)
```

---

## 6. 规则引擎实现

### 6.1 规则数据结构

```json
// rules/warranty_rules.json
{
  "rules": [
    {
      "id": "WARRANTY_001",
      "name": "质保期校验",
      "applies_to": ["troubleshoot", "exchange", "dispatch", "repair"],
      "condition": {
        "all": [
          {"fact": "product.purchase_date", "operator": "exists"},
          {"fact": "product.warranty_months", "operator": "exists"}
        ]
      },
      "check": "purchase_date + warranty_months > today",
      "on_pass": {"action": "allow"},
      "on_fail": {
        "action": "reject",
        "message": "该产品已过质保期（{warranty_months}个月），无法免费维修。",
        "alternative": "可提供付费维修服务，需要为您查询吗？"
      }
    },
    {
      "id": "DEALER_001",
      "name": "经销商授权校验",
      "applies_to": ["exchange", "dispatch", "repair"],
      "condition": {"fact": "channel", "operator": "equals", "value": "dealer"},
      "check": "dealer.authorized == true AND dealer.contract_expiry > today",
      "on_pass": {"action": "allow"},
      "on_fail": {
        "action": "manual",
        "message": "该经销商未在授权名录中或合同已过期，需人工核实。"
      }
    },
    {
      "id": "RETURN_001",
      "name": "退货窗口校验",
      "applies_to": ["return"],
      "check": "today - order.receive_date <= 30 AND product.unused == true",
      "on_pass": {"action": "allow"},
      "on_fail": {
        "action": "reject",
        "message": "超出30天退货窗口或产品已使用，不支持无理由退货。",
        "alternative": "如产品存在质量问题，可申请换货或维修。"
      }
    },
    {
      "id": "REFUND_001",
      "name": "退款金额校验",
      "applies_to": ["refund"],
      "check": "refund_amount <= order.paid_amount",
      "on_pass": {"action": "allow"},
      "on_fail": {
        "action": "reject",
        "message": "退款金额不能超过实付金额（{paid_amount}元）。"
      }
    },
    {
      "id": "EXCHANGE_001",
      "name": "换货前置条件",
      "applies_to": ["exchange"],
      "check": "troubleshooting_exhausted == true OR fault_type in ['无法修复', '硬件损坏']",
      "on_pass": {"action": "allow"},
      "on_fail": {
        "action": "reject",
        "message": "请先完成排障步骤，如无法解决再申请换货。"
      }
    },
    {
      "id": "REGION_001",
      "name": "区域服务策略",
      "applies_to": ["dispatch"],
      "check": "region in supported_regions",
      "on_pass": {"action": "allow"},
      "on_fail": {
        "action": "manual",
        "message": "该区域暂不支持上门维修，需人工确认替代方案。"
      }
    }
  ]
}
```

### 6.2 规则引擎实现

```python
import json
from datetime import datetime, timedelta
from typing import List, Dict, Any

class RuleEngine:
    def __init__(self, rules_path: str = "rules/warranty_rules.json"):
        with open(rules_path) as f:
            self.rules = json.load(f)["rules"]

    def validate(self, action_type: str, context: dict) -> dict:
        """
        校验业务操作是否合规
        返回: {passed: bool, failures: [...], warnings: [...], need_manual: bool}
        """
        failures = []
        warnings = []
        need_manual = False

        # 筛选适用的规则
        applicable = [r for r in self.rules
                      if action_type in r.get("applies_to", [])]

        for rule in applicable:
            # 检查规则条件是否满足
            if not self._check_condition(rule.get("condition"), context):
                continue

            # 执行规则检查
            result = self._evaluate_check(rule["check"], context)

            if result:
                # 通过
                if rule["on_pass"]["action"] == "allow":
                    continue
            else:
                # 不通过
                fail_action = rule["on_fail"]["action"]
                message = self._format_message(
                    rule["on_fail"]["message"], context
                )

                if fail_action == "reject":
                    failures.append({
                        "rule_id": rule["id"],
                        "rule_name": rule["name"],
                        "message": message,
                        "alternative": rule["on_fail"].get("alternative"),
                    })
                elif fail_action == "manual":
                    need_manual = True
                    warnings.append({
                        "rule_id": rule["id"],
                        "rule_name": rule["name"],
                        "message": message,
                    })

        return {
            "passed": len(failures) == 0 and not need_manual,
            "failures": failures,
            "warnings": warnings,
            "need_manual": need_manual,
            "checked_rules": [r["id"] for r in applicable],
        }

    def _check_condition(self, condition: dict, context: dict) -> bool:
        """检查规则前置条件"""
        if not condition:
            return True
        if "all" in condition:
            return all(self._check_condition(c, context)
                       for c in condition["all"])
        if "any" in condition:
            return any(self._check_condition(c, context)
                       for c in condition["any"])
        # 单条件
        fact = self._get_nested(context, condition["fact"])
        op = condition["operator"]
        value = condition.get("value")

        if op == "exists":
            return fact is not None
        if op == "equals":
            return fact == value
        if op == "in":
            return fact in value
        return True

    def _evaluate_check(self, check_expr: str, context: dict) -> bool:
        """
        评估检查表达式（简化版，生产环境用安全的表达式引擎）
        支持: >, <, >=, <=, ==, !=, AND, OR, 函数调用
        """
        # 简化实现：将表达式中的变量替换为 context 中的值，然后 eval
        # 生产环境建议用 simpleeval 或自定义 DSL
        try:
            local_ctx = self._flatten_context(context)
            local_ctx["today"] = datetime.now().date()
            # 安全 eval（白名单变量）
            result = eval(check_expr, {"__builtins__": {}}, local_ctx)
            return bool(result)
        except Exception:
            return False  # 表达式出错时默认不通过（安全优先）

    def _get_nested(self, obj: dict, path: str, default=None):
        """获取嵌套属性，如 'product.purchase_date'"""
        keys = path.split(".")
        for key in keys:
            if isinstance(obj, dict):
                obj = obj.get(key, default)
            else:
                return default
        return obj

    def _flatten_context(self, context: dict) -> dict:
        """将嵌套 context 拍平为 eval 可用的变量"""
        flat = {}
        for key, value in context.items():
            if isinstance(value, dict):
                for k, v in value.items():
                    flat[f"{key}.{k}"] = v
                    if isinstance(v, dict):
                        for kk, vv in v.items():
                            flat[f"{key}.{k}.{kk}"] = vv
            else:
                flat[key] = value
        return flat

    def _format_message(self, template: str, context: dict) -> str:
        """格式化消息模板中的变量"""
        try:
            return template.format(**self._flatten_context(context))
        except KeyError:
            return template


# 全局单例
rule_engine = RuleEngine()
```

### 6.3 质保政策数据

```json
// rules/warranty_policy.json
{
  "policies": [
    {
      "product_category": "吸奶器",
      "channel": "official",
      "region": "CN",
      "warranty_months": 24,
      "coverage": ["主机", "配件"],
      "return_days": 30
    },
    {
      "product_category": "吸奶器",
      "channel": "dealer",
      "region": "CN",
      "warranty_months": 12,
      "coverage": ["主机"],
      "return_days": 7
    },
    {
      "product_category": "扫地机器人",
      "channel": "official",
      "region": "CN",
      "warranty_months": 24,
      "coverage": ["主机", "电池"],
      "return_days": 30
    },
    {
      "product_category": "充电宝",
      "channel": "official",
      "region": "global",
      "warranty_months": 18,
      "coverage": ["主机"],
      "return_days": 30
    }
  ]
}
```

---

## 7. 异常处理与重试机制

### 7.1 LLM 调用重试

```python
def llm_call_with_retry(model: str, system: str, user: str,
                        response_format: str = "text",
                        max_retries: int = 2) -> dict:
    """带重试和降级的 LLM 调用"""
    for attempt in range(max_retries + 1):
        try:
            result = llm_client.call(
                model=model,
                system=system,
                user=user,
                response_format=response_format,
                timeout=30,
            )
            # JSON 格式校验
            if response_format == "json":
                parsed = json.loads(result)
                return parsed
            return result

        except json.JSONDecodeError:
            if attempt < max_retries:
                # 格式错误，重试时加强格式指令
                user += "\n\n注意：必须输出合法JSON，不要输出其他内容。"
                continue
            # 重试失败，返回兜底
            return {"error": "format_error", "raw": result}

        except Exception as e:
            if attempt < max_retries:
                time.sleep(1 * (attempt + 1))  # 指数退避
                continue
            # 模型调用失败，降级
            if model == "claude-3.5-sonnet":
                return llm_call_with_retry(
                    "claude-3-haiku", system, user, response_format, 1
                )
            raise
```

### 7.2 节点级降级

每个节点失败时的降级策略：

| 节点 | 失败类型 | 降级策略 |
|---|---|---|
| emotion_analysis | LLM 超时/错误 | 默认 emotion_level=calm, urgency=low |
| image_analysis | 模型错误/图片无效 | 跳过图片分析，标记 image_analysis=None，继续 |
| intent_disambiguation | LLM 错误 | 用关键词匹配做粗分类，标记低置信 |
| knowledge_retrieval | 检索服务不可用 | 返回空结果，触发升级 |
| troubleshooting | 步骤提取失败 | 直接转换货/升级流程 |
| rule_validation | 规则引擎错误 | 保守策略：标记 need_manual，转人工 |
| action_execution | 工具调用失败 | 告知用户系统繁忙，提供人工渠道 |
| response_generation | LLM 错误 | 用模板回复 + 关键信息填充 |

### 7.3 全局兜底

```python
def safe_node_execute(node_func, state, node_name):
    """节点执行的安全包装"""
    try:
        return node_func(state)
    except Exception as e:
        # 记录错误
        state["audit_trail"].append({
            "node": node_name,
            "error": str(e),
            "timestamp": datetime.now().isoformat(),
        })
        # 降级：生成兜底回复
        state["response"] = (
            "非常抱歉，系统暂时遇到问题。"
            "我已为您记录，稍后会有客服人员联系您。"
        )
        state["response_type"] = "text"
        state["need_escalation"] = True
        state["escalation_reason"] = f"节点{node_name}执行失败"
        return state
```

---

## 8. 审计与可观测性

### 8.1 审计日志结构

每个节点执行后记录：

```python
{
  "node": "emotion_analysis",           # 节点名
  "input_summary": "...",               # 输入摘要（脱敏）
  "output": {...},                      # 输出
  "confidence": 0.9,                    # 置信度
  "duration_ms": 320,                   # 耗时
  "model_used": "claude-3-haiku",       # 使用的模型
  "tokens_used": {"input": 150, "output": 80},  # token 消耗
  "retry_count": 0,                     # 重试次数
  "timestamp": "2026-09-10T12:00:00",   # 时间戳
}
```

### 8.2 会话级指标

每个会话结束后汇总：

```python
{
  "session_id": "...",
  "total_duration_ms": 45000,
  "turn_count": 5,
  "nodes_executed": ["emotion_analysis", "image_analysis", ...],
  "llm_calls": 8,
  "total_tokens": 2400,
  "route_taken": "troubleshoot",
  "resolution": "resolved" | "exchanged" | "escalated" | "unresolved",
  "escalation_reason": None,
  "user_emotion_start": 25,
  "user_emotion_end": 70,
  "retrieval_confidence_avg": 0.78,
}
```

---

## 9. 项目目录结构（Agent 层）

```
backend/app/agent/
├── __init__.py
├── graph.py                  # LangGraph 图构建
├── state.py                  # AgentState 定义
├── nodes/
│   ├── __init__.py
│   ├── emotion_analysis.py   # 情绪感知节点 + Prompt
│   ├── image_analysis.py     # 多模态理解节点 + Prompt
│   ├── intent_disambiguation.py  # 意图消歧节点 + Prompt
│   ├── routing.py            # 智能分流节点
│   ├── knowledge_retrieval.py    # 知识检索节点
│   ├── troubleshooting.py    # 排障引导节点 + Prompt
│   ├── rule_validation.py    # 规则校验节点
│   ├── action_execution.py   # 闭环办理节点
│   ├── response_generation.py    # 回复生成节点 + Prompt
│   ├── escalation.py         # 升级转人工节点
│   └── clarification.py      # 追问节点
├── tools/
│   ├── __init__.py
│   ├── search_kb.py          # 知识库检索工具
│   ├── order.py              # 订单/经销商查询工具
│   ├── warranty.py           # 质保查询工具
│   ├── actions.py            # 退款/换货/派单工具
│   └── escalation.py         # 转人工工具
├── rules/
│   ├── engine.py             # 规则引擎实现
│   ├── warranty_rules.json   # 质保/退换货规则
│   └── warranty_policy.json  # 质保政策数据
├── prompts/
│   ├── __init__.py
│   ├── emotion.py            # 情绪分析 Prompt
│   ├── image.py              # 图片分析 Prompt
│   ├── intent.py             # 意图消歧 Prompt
│   ├── troubleshooting.py    # 排障引导 Prompt
│   └── response.py           # 回复生成 Prompt
├── alias_table.py            # 产品别名表
└── audit.py                  # 审计日志
```

---

## 10. 开发优先级

| 阶段 | 内容 | 产出 | 预计 |
|---|---|---|---|
| A1 | State 定义 + 图骨架 + 3 个核心节点（情绪/消歧/回复） | 可跑通的基础对话 | 1 天 |
| A2 | 知识检索节点 + 排障引导节点 | 排障流程可用 | 1 天 |
| A3 | 分流节点 + 规则引擎 + 办理节点 | 闭环办理可用 | 1.5 天 |
| A4 | 多模态节点 + 升级节点 + 追问节点 | 全链路完整 | 1 天 |
| A5 | 异常处理 + 审计日志 + 重试机制 | 生产级稳定性 | 0.5 天 |
| A6 | 前后端联调 + 演示场景打磨 | 演示就绪 | 1 天 |

---

*本文档为 Agent 编排层开发规范，节点逻辑、Prompt 模板、工具接口、规则引擎以本文档为准。开发中如需调整，应更新本文档并记录变更。*
