# Agent 编排层详细设计

> 版本：v2.5
> 状态：Active（完整目标；当前持久模型 Worker 的实际范围见第 15 节）
> 最后更新：2026-09-27
> 文档层级：L2 模块详细设计
> 上游：[系统总体设计](../范围与总体设计/系统总体设计.md)
> 下游：Agent 代码、Schema、规则服务、工具适配器与测试
> 关联：[理解层专项设计](./理解层专项设计.md)、[Prompt 调优指南](./Prompt调优指南.md)、[知识库与数据处理方案](./知识库与数据处理方案.md)
> 导航：[文档中心](../README.md)
>
> 文档职责：作为 Agent State、节点、条件边、有界 Loop、规则合同和工具合同的唯一权威来源。

## 1. 设计目标

Agent 编排层将业务 SOP 实现为可恢复、可校验、可审计的状态机。核心形式是：

```text
Harness
  └── LangGraph
      ├── 模型节点：只产出候选事实或受证据约束的回复
      ├── 规则节点：确定性计算资格和动作许可
      ├── 工具节点：查询、提交业务命令和核验外部状态
      └── 人工节点：接管、必要审批和异常复核
```

约束：

- 不使用自由 ReAct 循环承载业务主线。
- 不由 LLM 判断经销商授权、质保或动作许可。
- 不将订单未命中当作经销商订单。
- 不在没有真实写接口时返回真实业务办理完成。
- 不保存或展示模型思维链。

核心算法见[复杂售后核心能力](./复杂售后Agent核心能力与研究依据.md)，真实执行见[L3 设计](./L3业务闭环与外部系统集成设计.md)，身份和事务见[API 设计](./API身份权限与持久化设计.md)。诊断及任务图由模型提出候选，规则验证器决定可执行集合。

## 2. 图结构

### 2.1 主图

```mermaid
flowchart TD
    Start([message_received]) --> Guard[input_guard]
    Guard --> Understand[understand_request]
    Understand --> RegisterTasks[register_service_tasks]
    RegisterTasks --> Handoff{handoff_required?}
    Handoff -- yes --> Escalate[escalate]
    Handoff -- no --> Complete{facts_complete?}
    Complete -- no --> Clarify[clarify]
    Clarify --> Wait([wait_user])
    Complete -- yes --> Boundary[service_boundary]
    Boundary --> InScope{in_scope?}
    InScope -- no/unknown --> Escalate[escalate]
    InScope -- yes --> TaskRoute{按持久任务及 SOP 路由}
    TaskRoute -- 故障或政策要求先排障 --> Retrieve[retrieve_knowledge]
    TaskRoute -- 公开政策咨询 --> PolicyAnswer[retrieve_and_verify_policy]
    TaskRoute -- 售后且不要求排障 --> OrderAccess[ensure_order_access]
    TaskRoute -- 投诉需人工处理 --> Escalate
    PolicyAnswer --> Close[closure_gate]
    Retrieve --> Grounded{evidence_sufficient?}
    Grounded -- no --> Budget{可修复且未达预算?}
    Budget -- yes --> Repair[retrieval_repair]
    Budget -- no --> Escalate
    Repair --> Retrieve
    Grounded -- yes --> Diagnose[update_diagnosis / plan_tasks]
    Diagnose --> ValidatePlan[validate_plan / select_next_step]
    ValidatePlan --> Troubleshoot[troubleshoot]
    Troubleshoot --> Outcome{user_feedback}
    Outcome -- resolved --> Resolved[finish_resolved]
    Outcome -- continue --> Diagnose
    Outcome -- unsafe_or_human_request --> Escalate
    Outcome -- exhausted --> NeedCase{after_sales_needed?}
    NeedCase -- no --> Escalate
    NeedCase -- yes --> OrderAccess
    OrderAccess --> AccessGranted{order_access_status}
    AccessGranted -- granted --> Order[lookup_order]
    AccessGranted -- verification_required/pending --> WaitOrderAccess([checkpoint / wait_order_verification])
    AccessGranted -- denied/expired --> Escalate
    Order --> OrderResult{order_lookup_status}
    OrderResult -- found --> Warranty[check_warranty]
    OrderResult -- error --> Escalate
    OrderResult -- not_found --> DealerInput[collect_dealer_evidence]
    DealerInput --> Dealer[validate_dealer]
    Dealer --> DealerResult{dealer_authorization}
    DealerResult -- unauthorized --> Seller[finish_seller_referred]
    DealerResult -- ambiguous --> DealerRetry{补证未达上限?}
    DealerRetry -- 是 --> DealerInput
    DealerRetry -- 否 --> Escalate
    DealerResult -- authorized --> Warranty
    Warranty --> WarrantyResult{warranty_status}
    WarrantyResult -- in_warranty --> Route[validate_service_action]
    WarrantyResult -- out_of_warranty --> OutPolicy[handle_out_of_warranty]
    OutPolicy --> Escalate
    WarrantyResult -- unknown --> Escalate
    Route --> Proposal[prepare_case_proposal]
    Proposal --> ApprovalNeeded{approval_required?}
    ApprovalNeeded -- yes --> Approval[request_approval]
    Approval --> WaitApproval([checkpoint / wait_approval])
    WaitApproval --> ApprovalEvent{approval_event}
    ApprovalEvent -- approved --> Confirm[request_user_confirmation]
    ApprovalEvent -- rejected/expired --> Replan[replan_or_stop]
    Replan --> Close
    ApprovalNeeded -- no --> Confirm
    Confirm --> Confirmed{confirmed?}
    Confirmed -- 修改 --> Route
    Confirmed -- 取消 --> Cancel[cancel_draft]
    Confirmed -- yes --> Record[commit_case_command]
    Record --> Recorded[case_submitted / wait_external]
    Recorded --> Event[回调或对账事件恢复]
    Event --> Verify[verify_case_effect]
    Verify --> Close[closure_gate]
    Resolved --> Close
    Seller --> Close
    Cancel --> Close
    Escalate --> WaitHuman([checkpoint / wait_human])
    WaitHuman --> Human[人工处理或显式交还]
    Human --> Reconcile[reconcile_state]
    Reconcile --> Close
    Close --> CanClose{所有任务闭合且无未决业务?}
    CanClose -- yes --> Survey[close_conversation / request_satisfaction]
    CanClose -- no --> Dispatch[等待对应用户/人工/业务事件后继续调度]
```

### 2.2 中断点

以下节点必须写入 Checkpoint 后中断：

- `clarify`：等待用户补充。
- `troubleshoot`：等待步骤反馈。
- `collect_dealer_evidence`：等待国家、卖家或凭证。
- `request_approval`：等待与当前 `proposal_hash` 绑定的审批结果。
- `request_user_confirmation`：等待绑定方案版本的业务确认。
- `escalate`：等待客服接管。
- `handoff_status=accepted`：等待人工回复或释放，AI 仅作内部建议。
- `wait_external`：等待持久 Worker、回调或对账，不占用模型请求。
- `wait_order_verification`：等待订单归属验证完成，不轮询或泄漏订单是否存在。

恢复事件进入统一入口，先验证身份、对象归属、`run_id/state_version` 和发送权，再从业务库读最新结果。该图表示主任务路径；任务调度器跟踪其他诉求，不能在主任务退出时丢弃它们。过保付费路径必须有正式政策模板，无模板则人工处理。

## 3. Agent State

消息记录保存沟通过程，State 保存当前处理进度，两者通过 `session_id` 关联。State 不是聊天记录数据库，也不是每次传给模型的完整 Prompt；业务任务、审批和回执的事实来源仍为领域库。

### 3.1 顶层结构

```python
class AgentState(TypedDict):
    session: "SessionState"
    control: "ControlState"
    understanding: "UnderstandingState"
    service_context: "ServiceContext"
    knowledge: "KnowledgeState"
    diagnosis: "DiagnosisState"
    task_plan: "TaskPlan"
    troubleshooting: "TroubleshootingState"
    pending_action: "PendingAction | None"
    response: "ResponseState"
    automation_outcome: "AutomationOutcome | None"
    automation_result: "AutomationResult | None"
    handoff_status: "HandoffStatus"
    conversation_status: "ConversationStatus"
    service_task_refs: list["ServiceTaskRef"]
    case_refs: list["CaseRef"]
    active_case_id: str | None
    audit_cursor: str | None


class ResponseState(TypedDict):
    content: str
    response_type: Literal[
        "text", "clarification", "troubleshoot_guide", "action_confirm", "escalation"
    ]
    evidence_refs: list[str]


class ServiceTaskRef(TypedDict):
    task_id: str
    version: int


class CaseRef(TypedDict):
    case_id: str
    version: int
```

枚举值使用小写 `snake_case`。字段缺失使用 `None`，不得以空字符串或“未知”文本代替。

### 3.2 会话与控制

```python
class SessionState(TypedDict):
    session_id: str
    run_id: str
    state_version: int
    current_message_id: str
    current_input: str
    attachment_ids: list[str]
    history_summary: str
    history_summary_ref: str | None
    history_summary_version: int | None
    history_covered_through_sequence_no: int | None
    created_at: str
    updated_at: str


class ControlState(TypedDict):
    controller: Literal["ai", "human"]
    controller_version: int
    assigned_agent_id: str | None
    graph_status: Literal["running", "waiting", "paused", "finished"]
    current_node: str
    retry_counts: dict[str, int]
    loop_counts: dict[str, int]
```

`controller_version` 用于接管和发送时的乐观锁校验。

以上摘要字段为待落地目标合同。完整消息存于 `messages`，`history_summary` 只加载当前节点有权使用且通过版本校验的必要摘要；无有效摘要时为空，引用与覆盖序号为 `None`，不能用过期摘要代替原文。

每轮恢复遵循以下规则：

1. 按会话授权与 Checkpoint 引用读取最新任务、事实、已尝试步骤、业务单和发送权；旧快照不能覆盖已完成的业务动作。
2. 替换 `current_message_id/current_input/attachment_ids`，清理临时响应、已消费反馈和失效检索结果。本轮没有新附件不等于再次分析上轮附件。
3. Harness 按节点预算组合当前必要结构化状态、近期消息和带来源的历史摘要。历史原文需要时按消息/证据引用获取，不默认全量重放。模型提出的假设与已确认事实保持不同标记。
4. 摘要记录覆盖序号与版本；来源更正、删除或撤权后失效。承诺必须能定位已发送消息或业务记录，不能由压缩摘要新增期限与保证。
5. 节点返回字段更新，由 reducer 合并；跨轮复用依据字段有效期和版本，而非“保留上一轮全部数据”。入口、恢复点和跳过节点由图设计决定，LangGraph 不要求每轮完整重跑所有节点。

买家“我的服务”和客服沟通记录均读取角色化业务投影/消息 API，不直接读取 Checkpoint。服务详情的 `service_ref` 是会话导航引用，不改变运行线程、消息主键或业务终态。

### 3.3 理解状态

```python
class FactEvidence(TypedDict):
    value: str
    confidence: float
    source_type: Literal["user_text", "attachment", "tool", "human"]
    source_id: str


class CandidateFact(TypedDict):
    value: str | None
    confidence: float
    evidence_status: Literal["confirmed", "missing", "conflict", "inferred"]
    evidence: list[FactEvidence]


class IntentCandidate(TypedDict):
    intent_candidate_id: str
    intent_type: Literal[
        "fault_diagnosis",
        "after_sales_request",
        "service_policy_query",
        "complaint",
        "human_request",
        "unknown",
    ]
    priority: Literal["critical", "high", "normal"]
    required_fields: list[str]
    evidence_refs: list[str]


class ServiceSignals(TypedDict):
    emotion_level: Literal["calm", "impatient", "anxious", "angry"]
    time_pressure: Literal["none", "stated", "urgent"]
    repeated_failure_count: int
    complaint_signal: bool
    explicit_human_request: bool
    safety_risk: bool
    queue_priority: Literal["normal", "high", "critical"]
    signal_evidence_refs: list[str]


class UnderstandingState(TypedDict):
    product_model: CandidateFact
    product_category: CandidateFact
    fault_type: CandidateFact
    affected_component: CandidateFact
    error_code: CandidateFact
    country: CandidateFact
    seller: CandidateFact
    purchase_date: CandidateFact
    requested_action: CandidateFact
    intent_candidates: list[IntentCandidate]
    primary_intent_candidate_id: str
    reported_completed_steps: list[CandidateFact]
    service_signals: ServiceSignals
    missing_fields: list[str]
```

意图与槽位语义、证据状态迁移和服务信号计算以[理解层专项设计](./理解层专项设计.md)为准。图片和 OCR 结果必须在 `evidence` 中保留 `source_id`；`conflict` 必须保留至少两个相互冲突的来源且 `value=None`；`inferred` 只能辅助追问或检索。涉及服务资格的候选事实必须达到 `confirmed`，且满足规则要求的证据来源/核验方式。`intent_candidates` 经 Schema 校验后必须由会话服务幂等登记为领域 `service_tasks`，State 只保存任务引用；任务图跟踪全部诉求，一次只向用户下发一个操作，独立只读任务可并行，互斥写操作必须串行。

证据详情存于证据账本，`source_id` 可解析出版本、SHA、区域/页码、有效期和核验方法。不能把“用户确认购买日期”自动等同“业务系统已验证购买资格”。

### 3.4 服务上下文

```python
class ServiceContext(TypedDict):
    service_boundary: Literal["in_scope", "out_of_scope", "unknown"]
    order_access_status: Literal[
        "verification_required", "pending", "granted", "denied", "expired"
    ]
    order_access_grant_id: str | None
    order_lookup_status: Literal["found", "not_found", "error", "not_checked"]
    order_channel: Literal["system_order", "dealer_order", "unknown"]
    order_ref: str | None
    dealer_authorization: Literal[
        "authorized", "unauthorized", "ambiguous", "not_checked"
    ]
    matched_dealer_id: str | None
    dealer_match_score: float | None
    warranty_status: Literal[
        "in_warranty", "out_of_warranty", "unknown", "not_checked"
    ]
    warranty_expires_at: str | None
    service_route: (
        Literal["self_service", "official_case", "seller_service", "manual_review"]
        | None
    )
    allowed_actions: list[str]
    blocked_actions: list[str]
    reason_codes: list[str]
    evidence_refs: list[str]
    dealer_directory_version: str | None
    warranty_policy_version: str | None
    service_rule_version: str | None
```

不变量：

- `not_found` 不自动修改 `order_channel`。
- `authorized` 不自动修改 `warranty_status`。
- `official_case` 必须有明确渠道、`in_warranty` 和完整证据。
- `unauthorized` 必须阻断官方寄修与补单。
- `error`、`ambiguous` 和 `unknown` 默认进入 `manual_review`。

### 3.5 知识、排障与动作

```python
class KnowledgeEvidence(TypedDict):
    chunk_id: str
    document_id: str
    title: str
    section: str
    version: str
    score: float
    excerpt: str


class KnowledgeState(TypedDict):
    query: str
    filters: dict[str, str]
    retrieval_status: Literal[
        "not_checked", "answerable", "no_answer", "conflict", "error"
    ]
    evidence: list[KnowledgeEvidence]
    confidence_level: Literal["high", "medium", "low", "none"]
    conflict_detected: bool


class TroubleshootingState(TypedDict):
    sop_id: str | None
    sop_version: str | None
    steps: list[dict]
    current_step_id: str | None
    completed_step_ids: list[str]
    outcome: Literal["pending", "resolved", "exhausted", "unsafe"]


class PendingAction(TypedDict):
    case_id: str
    proposal_id: str
    proposal_version: int
    proposal_hash: str
    approval_status: "ApprovalStatus"
    case_type: Literal[
        "dispatch_request", "repair_request", "replenishment_request",
        "replacement_request", "refund_request"
    ]
    summary: dict
    confirmation_id: str | None
    expires_at: str
    idempotency_key: str
    confirmed_at: str | None
```

`pending_action` 表示尚未提交的业务方案。方案变化使令牌失效；实际写操作只由命令服务和 Worker 执行。State 中引用确认记录 ID，明文令牌仅在买家确认投影生成，不进入持久 Checkpoint、审计或模型上下文。

### 3.6 四轴状态

```python
AutomationOutcome = Literal[
    "resolved", "case_submitted", "seller_referred", "escalated"
]
HandoffStatus = Literal[
    "none", "requested", "queued", "accepted", "released", "cancelled"
]
ConversationStatus = Literal[
    "open", "waiting_user", "waiting_human", "waiting_external", "closed"
]
CaseStatus = Literal[
    "draft", "awaiting_approval", "awaiting_user_confirmation", "recorded", "human_reviewing",
    "submitting", "accepted", "in_progress", "completed",
    "rejected", "cancelled", "manual_review"
]
ApprovalStatus = Literal[
    "not_required", "pending", "approved", "rejected", "expired"
]


class AutomationResult(TypedDict):
    run_id: str
    automation_outcome: AutomationOutcome
    reason_code: str
    user_summary: str
    evidence_refs: list[str]
    next_step: str
    finished_at: str


```

`graph_status=finished` 仅表示一次运行结束。`automation_result` 保留本次运行结果，恢复后新建 `run_id`，不能用新结果覆盖历史。业务单、`service_tasks`、审批、操作、回执和审计事件正文属于领域库事实，不复制进 Checkpoint；State 只保存 ID、已读版本和 `audit_cursor`，每次恢复先鉴权并 hydrate 最新投影。无业务单时摘要投影为 `case_status=none`，不能创建一张状态为 none 的业务单。

关闭门控由纯规则决定：领域库中所有 `service_tasks` 为 `completed/rejected/cancelled`，全部业务单为 `completed/rejected/cancelled` 或不存在，没有 `unknown/running/compensating` 操作，交接为 `none/released/cancelled`，且用户已确认排障解决或有可核验业务/转介结果。客户只关闭页面不触发业务关闭。

`escalate` 设置 `automation_outcome=escalated`、交接请求与 `waiting_human`，保存 Checkpoint 后结束当前执行；最终满意度由 `closed` 事件幂等创建，不能从 `escalate` 或 `recorded` 直接触发。

四轴的写入者和终止语义必须分开：

| 状态轴 | 权威写入者 | “结束”只表示 | 不能推出 |
|---|---|---|---|
| `automation_outcome` | Agent Run Reducer | 本次自动运行不再继续 | 会话关闭、人工完成或工单完成 |
| `handoff_status` | Takeover Coordinator | 本轮交接被释放/取消 | 业务单已处理 |
| `case_status` | Case Command/Worker/Reconciler | 单张业务单满足完成/拒绝/取消谓词 | 审批、接管或其他诉求已结束 |
| `conversation_status` | Closure Gate | 全任务、全业务单和交接满足关闭条件 | 任一单独节点成功即可关闭 |

强制归约规则：

1. `automation_outcome=escalated` 必须同时产生或引用活动 handoff，并令会话进入 `waiting_human`；不改写已有业务单，不创建满意度。
2. `case_status=awaiting_approval` 只等待审批；审批通过后才允许签发买家确认 challenge。`case_status=recorded` 只证明本地事务成功，根据执行模式进入 `waiting_human` 或 `waiting_external`，禁止写 `closed`。
3. `handoff_status=accepted` 只转移发送权；人工业务认领使用 `case_status=human_reviewing`，审批使用独立 `approval_status`，三者不能联动伪造。
4. 单张业务单 `completed` 后重新运行 `closure_gate`；还有未决 `service_task`、其他业务单、unknown 操作或活动交接时保持打开。
5. `conversation_status=closed` 只由 Closure Gate 写入；Agent、前端、Adapter 和客服均无直接设置权限。

### 3.7 诊断与任务计划

```python
class DiagnosisState(TypedDict):
    evidence_version: int
    hypotheses: list[dict]  # ID、SOP来源、支持/反证、待验证条件、状态
    candidate_question_ids: list[str]
    selected_question_id: str | None
    selection_reason_code: str | None


class TaskPlan(TypedDict):
    plan_version: int
    evidence_version: int
    tasks: list[dict]  # task_id、intent_id、依赖、前置条件、互斥组、预期效果
    active_task_ids: list[str]
    invalidated_task_ids: list[str]
    replan_count: int
```

各 dict 在实现中需拆成严格 Pydantic 类型，字段语义见[核心能力设计](./复杂售后Agent核心能力与研究依据.md)。计划不是执行许可；只有 `validate_plan` 通过且具备最新证据版本的步骤才可调度。

## 4. Harness 合同

### 4.1 节点执行包装

每个节点按固定顺序执行：

```text
校验前置状态
  -> 检查发送权和取消信号
  -> 执行节点并设置超时
  -> 校验结构化输出
  -> 应用置信门控
  -> 写入 State 引用与版本
  -> 追加领域审计并更新 audit_cursor
  -> 计算条件边
  -> 保存 Checkpoint
```

### 4.2 重试与超时

| 类型 | 最大次数 | 退避 | 失败结果 |
|---|---:|---|---|
| 模型结构化输出 | 2 | 短退避 | 规则降级或 `escalated` |
| 检索依赖 | 2 | 指数退避 | `escalated` |
| 订单查询 | 2 | 指数退避 | `order_lookup_status=error` |
| 本地业务命令 | 复用幂等键查询原操作 | 有界退避 | 保留操作并人工，不新建 |
| 外部写调用 | 不由 Graph 重试 | Worker 按 Adapter 能力查询/重试 | unknown 先对账 |
| SSE 推送 | 不在 Agent 内重试发送 | 由事件层续传 | 客户端按事件 ID 恢复 |

重试次数耗尽后必须进入明确状态，禁止继续自循环。

### 4.3 置信门控

阈值由评测配置管理，不写死在 Prompt：

| 结果 | 行为 |
|---|---|
| 高置信且无冲突 | 进入下一节点 |
| 中置信且可由一个问题补齐 | 进入 `clarify` |
| 低置信、无答案或来源冲突 | 进入 `escalate` |
| 规则输入缺失 | 补证或人工复核 |
| 明确人工请求或安全风险 | 立即进入 `escalate` |

## 5. 节点合同

### 5.1 输入与理解

| 节点 | 输入 | 输出 | 失败路径 | Prompt ID |
|---|---|---|---|---|
| `input_guard` | 消息、附件、身份 | 清洗结果、风险标记 | 拒绝输入或人工 | 无 |
| `understand_request` | 当前输入、历史摘要、附件观察 | 意图候选、候选事实、证据状态、服务信号 | `clarify` / `escalate` | `understand_request.v3` |
| `register_service_tasks` | 请求项、意图候选、当前任务引用 | 持久 `service_task` 引用与版本 | 冲突则 hydrate 后重算 | 无 |
| `clarify` | `missing_fields` | 单个最小追问 | 达轮数后人工 | `clarify.v1` |
| `service_boundary` | 产品、意图、风险 | 边界状态、原因码 | 人工或正确渠道 | 无 |

规则：

- `S1 Pro` 证据不足时不得只凭“不吸”确定品类。
- 当前业务场景确认后统一为 `S1 Pro 扫地机器人`。
- 服务信号可以影响回复、队列优先级、最短处理路径和接管时机，但不能改变服务资格或跳过强制安全步骤。
- 明确人工请求或安全风险必须在进入服务边界和知识排障前转人工。

### 5.2 知识与排障

| 节点 | 输入 | 输出 | 失败路径 | Prompt ID |
|---|---|---|---|---|
| `retrieve_knowledge` | 产品、故障、错误码、语言 | 检索状态、证据和置信等级 | 检索修复或人工 | 无 |
| `retrieval_repair` | 原查询、失败原因 | 改写后的结构化查询 | 达轮数后人工 | `retrieval_repair.v2` |
| `troubleshoot` | 已发布 SOP、当前步骤、反馈 | 下一步骤或结果 | 不安全/耗尽后退出 | `troubleshoot_response.v1` |
| `finish_resolved` | 已完成步骤、用户确认 | `resolved` | 无 | `final_response.v2` |
| `update_diagnosis` | 新证据、SOP 故障树 | 带来源的支持/反证与缺口 | 缺依据则澄清/人工 | `diagnosis_candidates.v1` |
| `plan_tasks` | 全部诉求、已确认事实、能力注册表 | 候选依赖图 | 无可行方案则人工 | `plan_tasks.v1` |
| `validate_plan` | 候选图、SOP、规则及预算 | 可执行任务集合 | 非法边/无来源步骤拒绝 | 无 |
| `select_next_step` | 允许步骤、假设及缺口 | 一个问题/用户步骤或只读任务 | 无增益时交接 | 无 |
| `retrieve_and_verify_policy` | 政策咨询、已确认产品/地区 | 已发布引用及可支持回答，完成该咨询任务 | 无依据则澄清/人工，不判断个案资格 | `final_response.v2` |

排障约束：

- 只执行命中 SOP 中的步骤。
- 一次只展示一个当前步骤。
- 用户反馈通过稳定 `step_id` 提交。
- 危险信号立即停止自动排障。
- 步骤耗尽后进入售后分流，不重复从头执行。

### 5.3 订单、经销商与质保

| 节点 | 输入 | 输出 | 关键约束 |
|---|---|---|---|
| `ensure_order_access` | 认证上下文、订单引用、验证材料、用途 | `order_access_status/order_access_grant_id` | 未授权不查询、不泄漏存在性 |
| `lookup_order` | 认证上下文、订单引用、`order_access_grant_id`、区域 | `found/not_found/error` | 授权无效时保持 `not_checked`；超时和错误不得写成未命中 |
| `collect_dealer_evidence` | 缺失字段 | 国家、卖家、凭证候选 | 最多两轮 |
| `validate_dealer` | 国家、卖家、购买时间、`dealer_directory_version` | 授权状态、分数、原因码 | 确定性规则 |
| `check_warranty` | 产品、渠道、购买时间、`warranty_policy_version` | 质保状态、到期日、原因码 | 不使用授权状态代替 |
| `handle_out_of_warranty` | 质保结论、生效政策 | 用户可见说明、可用付费路径或人工复核 | 不承诺免费服务 |
| `validate_service_action` | 服务上下文、诉求 | 允许/阻断动作 | 缺证据默认阻断 |

### 5.4 确认、办理与人工

| 节点 | 输入 | 输出 | 关键约束 |
|---|---|---|---|
| `prepare_case_proposal` | 动作、身份、规则、地址引用与版本 | 不可变方案快照、`approval_status` | 地址不归属或版本过期则拒绝 |
| `request_approval` | 当前方案哈希、审批规则 | 审批任务和 `awaiting_approval` | 审批与接管分离；拒绝/过期不签发确认 |
| `request_user_confirmation` | 已审批或无需审批的方案、用户身份、版本 | 确认记录和买家投影 | 说明具体动作、费用；审批未通过则拒绝 |
| `commit_case_command` | 确认记录、幂等键、方案哈希 | `case_id/operation_id`、recorded | 同事务，尚不表示上游受理 |
| `wait_external` | 操作和业务单引用 | `case_submitted`、中断 | 由 Worker 执行，不占用模型请求 |
| `verify_case_effect` | 回调/对账后的权威业务状态 | 任务结果、未决点 | 按业务完成谓词校验 |
| `escalate` | 原因、状态摘要、服务信号 | 人工交接记录 | 区分确认、推断、缺失和冲突事实 |
| `finish_seller_referred` | 未授权结论、基础建议 | `seller_referred` | 不承诺官方寄修/补单 |
| `closure_gate` | hydrate 后的全部 service_tasks、业务单、未决操作与交接 | 可关闭/继续等待 | 不以登记、审批或升级作为关闭理由 |
| `request_satisfaction` | 已提交的 closed 事件 | 最终评价邀请 | 按关闭版本去重；失败不改变业务 |

## 6. 条件边

条件边必须由纯函数计算。示例：

```python
def route_after_order(state: AgentState) -> str:
    status = state["service_context"]["order_lookup_status"]
    if status == "found":
        return "check_warranty"
    if status == "not_found":
        return "collect_dealer_evidence"
    return "escalate"


def route_after_dealer(state: AgentState) -> str:
    authorization = state["service_context"]["dealer_authorization"]
    if authorization == "authorized":
        return "check_warranty"
    if authorization == "unauthorized":
        return "finish_seller_referred"
    if (
        authorization == "ambiguous"
        and state["control"]["loop_counts"].get("dealer_evidence", 0) < 2
    ):
        return "collect_dealer_evidence"
    return "escalate"
```

条件函数不能调用模型、网络或数据库。

## 7. 工具合同

### 7.1 通用信封

```json
{
  "request_id": "req_123",
  "status": "ok",
  "data": {},
  "error_code": null,
  "error_message": null,
  "source_version": "2026-09-24",
  "occurred_at": "2026-09-24T10:00:00Z"
}
```

信封 `status` 只表示调用是否成功，统一为 `ok` 或 `error`。`found/not_found`、`authorized/unauthorized/ambiguous`、`in_warranty/out_of_warranty/unknown` 等领域结果必须放在 `data` 的强类型字段中；检索结果使用 `data.retrieval_status=answerable|no_answer|conflict`。调用方不能通过空对象或空数组猜测业务状态。

经销商、质保和服务动作规则的 `data` 还必须包含 `rule_id`、`rule_version` 和 `reason_code`；规则版本与名录、政策等数据源版本分别记录。

### 7.2 `lookup_order`

输入：

```json
{
  "request_id": "req_order_001",
  "auth_context_ref": "auth_context_001",
  "order_reference": "masked_order_reference",
  "order_access_grant_id": "grant_001",
  "region": "cn"
}
```

输出 `data`：

```json
{
  "order_access_status": "granted",
  "order_lookup_status": "found",
  "order_ref": "order_ref_001",
  "product_model": "S1 Pro",
  "purchase_date": "2026-01-10",
  "warranty_expires_at": "2028-01-09"
}
```

工具网关从服务端运行上下文解析认证主体，不接受模型伪造主体。缺失、过期、用途不符或订单引用不匹配的授权统一返回 `order_access_status=verification_required`、`order_lookup_status=not_checked`，不调用订单系统，也不暴露订单是否存在；仅 `granted` 时返回最小必要字段。

### 7.3 `validate_dealer`

输入：

```json
{
  "request_id": "req_dealer_001",
  "country": "CN",
  "seller": "normalized seller name",
  "purchase_date": "2026-01-10",
  "dealer_directory_version": "dealer-2026-09"
}
```

输出：

```json
{
  "dealer_authorization": "authorized",
  "matched_dealer_id": "dealer_001",
  "dealer_match_score": 0.94,
  "rule_id": "dealer_authorization",
  "rule_version": "v1",
  "reason_code": "country_exact_seller_alias_match",
  "evidence_refs": ["dealer-2026-09:dealer_001"]
}
```

只有国家精确匹配后才允许执行卖家模糊匹配。`dealer_match_score` 不达高置信阈值或多候选接近时返回 `dealer_authorization=ambiguous`。名录须明确覆盖的国家/产品/时段及完整性；不完整名录的未命中同样返回 ambiguous，不能直接作未授权结论。

### 7.4 `check_warranty`

输入：

```json
{
  "request_id": "req_warranty_001",
  "product_model": "S1 Pro",
  "order_channel": "dealer_order",
  "purchase_date": "2026-01-10",
  "country": "CN",
  "warranty_policy_version": "warranty-2026-09"
}
```

输出包含 `warranty_status`、`warranty_expires_at`、`rule_id`、`rule_version`、`reason_code` 和 `evidence_refs`。

### 7.5 `retrieve_knowledge`

输入包含结构化查询、产品过滤、语言和发布索引版本。输出只能包含 `published` 知识及文档引用。详细合同见[知识库方案](./知识库与数据处理方案.md)。

### 7.6 `request_approval` 与 `commit_case_command`

`request_approval` 只接收已持久化的 `proposal_id/proposal_hash/approval_rule_id`，返回 `approval_id/approval_status/case_status`。审批通过或无需审批后才可签发买家确认 challenge；方案哈希变化使审批和确认同时失效。

输入：

```json
{
  "idempotency_key": "case_001:proposal_v1:submit",
  "confirmation_id": "confirmation_001",
  "case_id": "case_001",
  "proposal_id": "proposal_001",
  "proposal_hash": "<canonical-payload-sha256>"
}
```

输出：

```json
{
  "case_status": "recorded",
  "approval_status": "approved",
  "case_id": "case_001",
  "operation_id": "operation_001",
  "integration_mode": "sandbox",
  "external_refs": []
}
```

禁止返回虚构的外部工单号、物流号或退款状态。

原 `record_case/finish_case_recorded` 节点淘汰。API 负责校验并消费用户令牌，Graph 只持确认记录引用；命令服务重新核验身份、方案、审批和规则，不信任 Graph 传入的自由字典资格。执行和回执合同见[L3 设计](./L3业务闭环与外部系统集成设计.md)。

旧 `/api/action/confirm` 的迁移适配层只能把上述结果投影为 `tracking_id=LOCAL-CASE-*`、`external_status=pending_human_confirmation`、`terminal_state=case_recorded`。该投影不回写 Agent State，不得生成 `TKT-*`，也不得触发完成文案或最终满意度。

### 7.7 `escalate_to_human`

输入包含 `reason_code`、队列优先级、主/延期意图、四态候选事实、服务信号、证据、已完成步骤和待确认事项。输出包含队列 ID 和接管状态。

## 8. 服务路由规则

| 条件 | `service_route` | 终态/下一步 |
|---|---|---|
| 服务边界内，仍在排障 | `self_service` | 继续有限排障 |
| 系统订单或授权经销商，且在保、证据完整 | `official_case` | 核验订单归属与动作政策，必要审批后由买家确认，再 `commit_case_command` |
| 经销商确认未授权 | `seller_service` | `seller_referred` |
| 订单查询错误 | `manual_review` | `escalated` |
| 经销商匹配歧义 | `manual_review` | 补证或 `escalated` |
| 授权但质保未知 | `manual_review` | 补证或 `escalated` |
| 已过保 | `manual_review` | 按政策说明付费路径或 `escalated` |
| 规则未覆盖或高风险 | `manual_review` | `escalated` |

规则结果必须包含稳定原因码，例如：

- `order_query_failed`
- `order_verification_required`
- `dealer_country_missing`
- `dealer_match_ambiguous`
- `dealer_unauthorized`
- `warranty_evidence_missing`
- `warranty_expired`
- `knowledge_low_confidence`
- `safety_risk_detected`

## 9. 人工接管与发送权

### 9.1 状态机

```text
none -> requested -> queued -> accepted -> released
requested / queued -> cancelled（显式撤回并通过恢复检查）
```

`controller` 表示当前发送权归属，`handoff_status` 表示交接生命周期。AI 发送要求 controller=ai 且交接为 none/released/cancelled；人工发送要求 controller=human 且交接为 accepted、当前客服匹配。requested/queued 暂停新的自动业务回复，系统交接通知按独立消息类型投影。旧 `takeover_status` 仅保留迁移适配，不进入新 State。

同一会话后续可再次请求人工，从 released/cancelled 新建 handoff 记录进入 requested，保留上一轮历史。知识咨询、投诉和无需重复排障的售后按注册任务路由，不强制所有诉求经过完整排障。公开政策引用不能替代个案动作资格。

### 9.2 并发约束

- 接管与释放请求携带 `expected_controller_version`。
- 后端原子更新 `controller` 和版本。
- AI 在生成后、发送前再次读取发送权。
- 接管成功后，所有尚未发送的买家侧 AI 回复立即失效。
- 人工持发送权时模型输出只能作为带来源引用的内部建议，必须经客服编辑或确认后发送。
- 交还 AI 前重新校验事实、业务状态和待办；不得复用接管前生成的草稿。
- 人工和 AI 消息使用同一序列号生成器。
- 重复接管返回 `409 conflict`，不能产生双重控制者。
- 交接、审批、人工代办与异常复核分别建立队列任务；每项包含负责人、租约、首响/解决 SLA 和升级级别。
- 租约过期自动回队列并告警，SLA 超时转派或升级值班队列；不得静默交回 AI、自动批准、自动拒绝或关闭任务。

授权检查和消息提交必须处于同一原子边界，避免“检查后被接管、仍发出消息”。外部渠道的在途请求不能撤销，按[API 设计](./API身份权限与持久化设计.md#63-发送权的线性化点)完成冻结、回执核对与交接。

## 10. 事件与审计

每个关键节点记录：

```json
{
  "event_id": 42,
  "session_id": "session_001",
  "node": "validate_dealer",
  "status": "completed",
  "input_refs": ["attachment_001"],
  "output_summary": {
    "dealer_authorization": "ambiguous",
    "reason_code": "multiple_close_matches"
  },
  "rule_id": "dealer_authorization",
  "rule_version": "v1",
  "source_versions": {
    "dealer_directory": "dealer-2026-09"
  },
  "duration_ms": 18,
  "occurred_at": "2026-09-24T10:00:00Z"
}
```

不得记录：

- 模型思维链。
- 密钥、访问令牌和完整 Prompt。
- 未脱敏的个人信息。
- 无必要的附件全文。

## 11. Prompt 与回复

Agent 节点只引用 Prompt ID：

| 节点 | Prompt ID |
|---|---|
| 请求理解 | `understand_request.v3` |
| 最小追问 | `clarify.v1` |
| 检索修复 | `retrieval_repair.v2` |
| 排障表达 | `troubleshoot_response.v1` |
| 人工交接摘要 | `handoff_summary.v2` |
| 最终回复 | `final_response.v2` |
| 诊断候选 | `diagnosis_candidates.v1` |
| 任务候选图 | `plan_tasks.v1` |

Prompt 正文、Few-shot 和版本记录只在[Prompt 调优指南](./Prompt调优指南.md)维护。

## 12. 异常处理

| 异常 | 状态写入 | 路径 |
|---|---|---|
| 模型超时 | `model_timeout` | 重试后规则降级或人工 |
| Schema 非法 | `schema_invalid` | 修复提示重试，耗尽后人工 |
| 知识服务不可用 | `retrieval_error` | 不生成确定答案，人工 |
| 订单查询超时 | `order_lookup_status=error` | 人工，不进入经销商核验 |
| 规则版本缺失 | `policy_unavailable` | 阻断动作并人工 |
| 业务提交超时 | 保留原操作及幂等键，外部结果 unknown | 查询/对账或人工，不重复建单 |
| 接管冲突 | `controller_conflict` | 重新拉取服务端状态 |

## 13. 测试要求

### 13.1 单元测试

- 每个条件边和服务路由组合。
- `not_found` 与 `error` 不混淆。
- 授权与质保不互相推导。
- 经销商国家精确匹配、别名、OCR 错误和歧义样本。
- 候选事实四态迁移、来源缺失拒绝和文本/图片冲突。
- 明确人工请求与安全风险在排障前升级。
- 多意图依赖、互斥、失效重规划与所有诉求闭合；向用户一次只下发一个动作。
- Loop 轮数耗尽后的退出。
- 幂等登记和重复确认。
- 接管版本冲突和 AI 发送前二次校验。
- 接管后旧 AI 草稿失效，Copilot 草稿不会自动发送。
- 交还 AI 前状态不完整时拒绝恢复自动发送。

### 13.2 场景测试

- 排障成功进入 `resolved`。
- 低置信进入 `escalated`。
- 非授权经销商进入 `seller_referred`。
- 授权且在保、订单归属及动作规则通过，确认后进入 recorded，继续核验受理和完成。
- 升级后立即中断，排队/接管不触发最终满意度。
- 多业务单中一单完成不提前关闭会话。
- 订单查询异常不进入经销商路径。
- 人工接管后 AI 不向买家发送。

## 14. 实施顺序

| 阶段 | 内容 | 完成条件 |
|---|---|---|
| A1 | State、Schema、原因码和条件边 | 规则单测通过 |
| A2 | Harness、Checkpoint 和有限 Loop | 可中断、恢复和收敛 |
| A3 | 知识、订单、经销商、质保工具 | 契约测试通过 |
| A4 | 服务路由、确认与 L3 执行 | 四轴迁移、回执及完成谓词通过 |
| A5 | 人工接管和角色化事件 | 访客/买家与工作人员的授权投影及并发测试通过，工作人员操作权限不新增用户角色 |
| A6 | 百炼 Provider 与真实不可用降级 | 故障注入通过；合成响应仅用于隔离测试 |

## 15. 当前实现差距

旧 Mock Graph 已删除。当前 `backend/app/model.py` 使用 PostgreSQL 持久任务、领取租约和兼容 OpenAI 的模型请求；读取近期 8 条消息、工作人员摘要及实际 BM25 检索片段。引用限于本次检索集合；新消息、人工接管、关闭或任务重新领取后抑制过期结果。

人工发送权、消息、附件和方案任务已在服务端校验与持久保存。模型未配置时显示系统不可用提示，不提供预设 AI 回答；外部业务未接入，不允许模型执行或伪造完成。当前代码限定 S1 Pro / T2080。

仍未实现 LangGraph/Checkpointer、完整 `service_context`、结构化视觉证据、SOP 假设/任务图、自动分流、订单/经销商/质保工具、L3 业务执行及正式提供商效果验收。当前 Worker 不是本文完整 Graph 的替代实现；后续须同步合同、类型和自动测试。
