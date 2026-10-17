# Agent 编排层详细设计

> 版本：v3.6
> 状态：Active（完整目标；当前持久模型 Worker 的实际范围见第 15 节）
> 最后更新：2026-10-17
> 文档层级：L2 模块详细设计
> 上游：[系统总体设计](../../范围与总体设计/系统总体设计.md)
> 下游：Agent 代码、Schema、规则服务、工具适配器与测试
> 关联：[理解层专项设计](./理解层专项设计.md)、[Prompt 调优指南](./Prompt调优指南.md)、[知识库与数据处理方案](../05-知识与数据/知识库与数据处理方案.md)
> 导航：[文档中心](../../README.md)
>
> 文档职责：作为 Agent State、多智能体职责与委派、节点、条件边、有界 Loop、规则合同和工具合同的唯一权威来源。

## 1. 设计目标

Agent 编排层将业务 SOP 实现为可恢复、可校验、可审计的状态机。核心形式是：

```text
Harness
  └── LangGraph 协调主图
      ├── 协调智能体：理解、分派、汇总与统一回复草稿
      ├── 订单智能体子图：选择查询任务、查询订单/物流、验证结果
      ├── 知识智能体子图：检索产品资料、有限修复、提出排障候选
      ├── 规则智能体子图：整理输入、调用确定性规则、报告资格与缺口
      ├── 后端门控：证据、资格、确认、命令与发送权
      └── 人工中断：接管、必要审批和异常复核
```

约束：

- 不使用自由 ReAct 循环承载业务主线。
- 不由 LLM 判断经销商授权、质保或动作许可。
- 不将订单未命中当作经销商订单。
- 不在没有真实写接口时返回真实业务办理完成。
- 不保存或展示模型思维链。

核心算法见[复杂售后核心能力](./复杂售后Agent核心能力与研究依据.md)，真实执行见[L3 设计](../04-业务与接口/L3业务闭环与外部系统集成设计.md)，身份和事务见[API 设计](../04-业务与接口/API身份权限与持久化设计.md)。诊断及任务图由模型提出候选，规则验证器决定可执行集合。

本轮比赛实现协调、订单、知识、规则四类智能体。各专家具有独立任务、受限上下文、
工具白名单和有界处理子图，通过 §2.3 的委派合同协作；规则函数和人工节点仍是
确定性控制组件，不另称智能体。可共用基础模型，智能体分工不等于模型数量。
当前 Worker 到可恢复主链的文件改造、数据迁移和测试顺序见
[升级改造实施方案](../01-方案与实施/售后智能体升级改造实施方案.md)。媒体及多端包装不阻塞本轮。

## 2. 图结构

### 2.1 主图

下图是业务条件与中断的权威主链；各节点在 §2.3 的智能体归属下执行。
协调主图调度专业子图，保持本节业务顺序、授权与确认门控。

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
    TaskRoute -- 产品使用或公开政策咨询 --> PolicyAnswer[retrieve_and_verify_policy]
    TaskRoute -- 物流或售后且不要求排障 --> OrderAccess[ensure_order_access]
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
    OrderResult -- found --> GoalRoute{业务任务类型}
    OrderResult -- error --> Escalate
    OrderResult -- not_found --> DealerInput[collect_dealer_evidence]
    DealerInput --> Dealer[validate_dealer]
    Dealer --> DealerResult{dealer_authorization}
    DealerResult -- unauthorized --> Seller[finish_seller_referred]
    DealerResult -- ambiguous --> DealerRetry{补证未达上限?}
    DealerRetry -- 是 --> DealerInput
    DealerRetry -- 否 --> Escalate
    DealerResult -- authorized --> GoalRoute
    GoalRoute -- 物流 --> Logistics[lookup_logistics]
    Logistics --> ShippingGoal{仅查询或申请补发}
    ShippingGoal -- 仅查询 --> ShippingAnswer[verify_shipping_answer / finish_task]
    ShippingAnswer --> Close
    ShippingGoal -- 补发 --> ShipRule[validate_shipping_action]
    ShipRule --> Route[validate_service_action / evidence_gate]
    GoalRoute -- 故障换货或寄修 --> Warranty[check_warranty]
    GoalRoute -- 退款政策不完整 --> RefundReview[prepare_manual_refund_review]
    RefundReview --> Route
    Warranty --> WarrantyResult{warranty_status}
    WarrantyResult -- in_warranty --> Route
    WarrantyResult -- out_of_warranty --> OutPolicy[handle_out_of_warranty]
    OutPolicy --> Escalate
    WarrantyResult -- unknown --> Escalate
    Route --> Eligible{规则允许且材料齐全}
    Eligible -- 缺材料 --> CollectCase[collect_case_evidence]
    CollectCase --> Wait
    Eligible -- 拒绝或未知 --> Escalate
    Eligible -- 是或允许登记人工审核 --> Proposal[prepare_case_proposal]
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

- `clarify`：等待用户补充。（已实现：理解层 `missing_info` 与检索层 `no_answer` 双触发，前端选项卡片/填空卡，材料提交后从 `dispatch` 安全恢复；2026-10-17 起与确定性追问共用 `clarification_budget.v1`）
- `troubleshoot`：等待步骤反馈。
- `collect_dealer_evidence`：官方订单明确 `not_found` 后显示复合信息卡，等待买家核对国家、卖家、购买日期和凭证；查询 `error` 不进入该节点。
- `request_approval`：等待与当前 `proposal_hash` 绑定的审批结果。
- `request_user_confirmation`：等待绑定方案版本的业务确认。
- `escalate`：等待客服接管。
- `handoff_status=accepted`：等待人工回复或释放，AI 仅作内部建议。
- `wait_external`：等待持久 Worker、回调或对账，不占用模型请求。
- `wait_order_verification`：等待订单归属验证完成，不轮询或泄漏订单是否存在。

恢复事件进入统一入口，先验证身份、对象归属、`run_id/state_version` 和发送权，再从业务库读最新结果。该图表示主任务路径；任务调度器跟踪其他诉求，不能在主任务退出时丢弃它们。过保付费路径必须有正式政策模板，无模板则人工处理。

### 2.3 多智能体职责与协作合同

| 智能体 | 独立任务与有界决策 | 可用能力/工具 | 返回内容 | 权限限制 |
|---|---|---|---|---|
| 协调 `coordinator` | 理解全部诉求、消歧、分派、汇总、选下一问题/步骤/方案草稿 | 理解/VLM、任务规划、委派调度、后端方案与交接服务 | 主计划、当前动作、用户回复草稿及交接摘要 | 不改写规则结论；发送及登记必须通过后端 |
| 订单 `order` | 在授权范围选对应订单行/包裹，决定所需查询与有限结果修复 | `lookup_order`、`lookup_logistics` | 查询状态、行/包裹引用、轨迹、日期/质保来源及缺口 | 不签发授权、不搜索他人订单、不判断在保或办理资格 |
| 知识 `knowledge` | 根据已确认 PN 查资料、有限改写、整理假设与下一 SOP 候选 | `retrieve_knowledge`、诊断候选能力 | 发布来源、支持度、SOP/假设/步骤候选、无答案/冲突状态 | 不跨产品检索，不创造官方步骤，不判断个案资格 |
| 规则 `rule` | 选择已注册核验任务，整理证据输入，检查缺口并汇总规则结果 | `validate_dealer`、`check_warranty`、`evaluate_case_eligibility`、步骤/计划验证器 | 规则决策引用、允许/阻断动作、缺材料、原因码与解释摘要 | LLM 不批准资格，不覆盖纯函数结果，无办理写工具 |

四类身份是运行时职责，不新增用户角色。专家可选择注册任务内的下一查询或核验，
不能递归委派或自由讨论；工具函数仍是实际查数和算规则的执行者。
每个专家采用“加载任务→受约束规划→工具→验证→完成/缺口/失败”的有界子图，
不是把一次检索函数、四个 Prompt 名称或四次模型调用当作协作。
图片识别由协调智能体调用理解层，知识智能体消费结构化观察，不新增视觉智能体。

#### 2.3.1 委派与结果

下列为内部目标合同；实施时定义为严格 Pydantic 模型，`extra=forbid`，
按 `agent_role` 使用判别联合约束 `task_input/result`，禁止自由参数字典。
ID、版本、白名单和预算均由 Harness 构造，模型只提出经校验的任务选择。

| 合同 | 必需字段 | 校验与用途 |
|---|---|---|
| `AgentDelegation` | `delegation_id/session_id/parent_run_id/service_task_id/agent_role/agent_version` | server 生成；明确当前委派关联哪个用户诉求 |
| 输入绑定 | `input_hash/input_evidence_version/expected_task_version/controller_version/parent_lease_epoch` | SHA-256 绑定规范化任务输入与引用版本，拒绝过期结果 |
| 任务与依赖 | `task_kind/task_input/dependency_result_refs/evidence_refs/allowed_tool_ids` | 只能选已注册模板；依赖引用含版本；工具权限取服务器白名单交集 |
| 子任务控制 | `budget_ref/deadline_at/checkpoint_ref` | 共享总预算中的分配额度；不能自行重置预算 |
| `AgentResult` | `result_id/version/delegation_id/attempt_id/parent_run_id/agent_role/input_hash/input_evidence_version/status/result/evidence_refs/tool_run_refs` | server 生成结果 ID/版本；返回类型匹配角色，事实与结论可解析到授权来源 |
| 结果说明 | `missing_fields/reason_codes/conflict_refs/next_task_candidates` | 确定性结果引用与模型建议分开；候选不能触发新任务或办理 |
| 用量与复现 | `agent_version/prompt_versions/model_version/duration_ms/usage` | 保存实际尝试用量，parent/child trace 可关联，不存思维链 |

`AgentResult.status=completed|needs_input|conflict|failed|cancelled` 是委派结果，
不代表业务完成。`completed` 也可对应工具成功返回 `order_lookup_status=not_found`、
`retrieval_status=no_answer` 或资格被拒绝；领域状态继续使用 §7 信封。
调用错误为 `failed`，不能伪装成未找到或无答案。
运行记录另用 `pending/running/completed/needs_input/conflict/failed/cancelled`；
业务 `service_task`、业务单和四轴状态不复用这套枚举。

`OrderResult` 保存授权引用与订单/包裹/观察引用；`KnowledgeResult` 保存产品 PN、
检索状态、`found`、来源及 SOP 候选；`RuleResult` 保存规则决策引用、允许/禁止动作与缺口。
专业结果持久化后再发布结果引用。字符串摘要不能代替工具状态、规则记录或证据。

`KnowledgeResult.found` 表示知识专家是否获得可用回答材料，等于“存在达到支持阈值的
回答来源或命中已发布 SOP”；它必须与 `status=supported/no_answer` 一致。回答检索内部的
`found` 只表示存在达到阈值的 `Document/Chunk` 来源，不包含 SOP。旧持久结果缺少该字段时
仅按 `sources/sop_id` 兼容推导；新结果必须显式写入。来源的 `confidence` 是
`support_bps / 10000` 的归一化排序分，不是校准概率，`score_kind` 固定为 `rank_score`。

#### 2.3.2 依赖调度与汇总

1. 协调智能体提出任务分派，纯验证器检查模板、无环依赖、权限、输入和预算。
2. 产品 PN 已确认才调度知识子图；订单授权有效才调度订单子图。
   独立订单/知识查询可并行，每会话仅有一个协调主运行，最多两个并行专家。
3. 规则子图按具体动作消费已校验依赖：换货需排障反馈、购买/质保证据和材料；
   物流补发需对应包裹轨迹与收货确认，不等待 SOP/在保；退款政策缺失仅作登记审核。
4. 专家缺字段时返回 `needs_input`，协调智能体合并缺口并选择一个用户问题；
   不让三个专家分别发问。允许先发送有独立证据的物流结果并保存未决故障任务。
5. Reducer 校验结果 ID、归属、版本、依赖和来源后归并。事实冲突保留双方来源，
   协调智能体请求澄清/人工，不能按完成先后或多数意见选一个结论。
6. 协调智能体仅依据合并证据、纯规则与领域状态生成回复或方案草稿；
   §9 的发送权检查和 L3 命令服务仍是最终提交边界。

专家没有主 `AgentState` 的直接写权限，子状态只存任务、局部计划、预算和引用。
专业输出由受控 reducer 应用，业务事实仍由领域服务写入。
`assigned_agent_id` 在 §3.2 指人工接管工作人员，不能拿它表示专家身份。

#### 2.3.3 持久化、中断与失败

委派领取、结果写入与结果引用事件采用持久记录/租约和事务去重；
同一逻辑委派的重试保留 `delegation_id`，各次 `attempt_id` 留历史，
只有当前租约和版本的结果可生效。输入改变创建新委派版本，不复用旧结果。
专家等待用户时结束本次作业，协调主图保存缺口并中断，不能留三个模型请求挂起。

恢复先读取领域事实、委派和工具记录；已完成且仍有效的只读结果可复用。
父运行重领后重新绑定子任务租约，旧 Worker 的迟到结果不能生效；
新输入、更正产品、撤回授权或人工命令使依赖结果和方案失效，按影响范围重算。
Checkpoint 不保存另一套订单、规则或办理真值，不假定与领域事务跨库原子。

任何专家发现安全/明确人工信号，都可调用后端受控中断入口，无需等待其他专家。
请求人工时原子撤销主运行外发许可并取消未完成委派；在途只读调用无法撤销时，
结果仅作审计记录，不合并为新动作。工作人员显式交还后新建主运行，
重新校验有效结果，不能直接发送接管前的汇总草稿。

工具失败只重试对应专家，受全局预算约束；订单错误不走经销商假设，
知识无答案不产生排障步骤，规则缺失不默认允许。汇总不能补造失败专家的结论。
独立任务可继续，依赖该结果的任务保持阻断或交人工。

## 3. Agent State

消息记录保存沟通过程，State 保存当前处理进度，两者通过 `session_id` 关联。State 不是聊天记录数据库，也不是每次传给模型的完整 Prompt；业务任务、审批和回执的事实来源仍为领域库。

### 3.1 顶层结构

```python
PublicStage = Literal[
    "accepted", "understanding", "confirming_product", "searching_guidance",
    "checking_order", "checking_policy", "preparing_next_step",
    "waiting_user", "waiting_human", "finished"
]


class AgentState(TypedDict):
    session: "SessionState"
    control: "ControlState"
    understanding: "UnderstandingState"
    service_context: "ServiceContext"
    knowledge: "KnowledgeState"
    diagnosis: "DiagnosisState"
    task_plan: "TaskPlan"
    collaboration: "CollaborationState"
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


class CollaborationState(TypedDict):
    coordinator_run_id: str
    delegation_refs: list["DelegationRef"]
    result_refs: list["AgentResultRef"]
    pending_dependency_refs: list[str]
    budget_ref: str


class DelegationRef(TypedDict):
    delegation_id: str
    version: int


class AgentResultRef(TypedDict):
    result_id: str
    version: int


class ClaimEvidenceBinding(TypedDict):
    claim_id: str
    claim_type: Literal["product", "troubleshooting", "policy", "business_status"]
    evidence_refs: list[str]
    support_status: Literal["supported", "partial", "unsupported", "conflict"]


class ResponseState(TypedDict):
    content: str
    response_type: Literal[
        "text", "clarification", "troubleshoot_guide", "action_confirm", "escalation"
    ]
    locale: str
    question_id: str | None
    next_action: Literal[
        "none", "reply", "provide_evidence", "follow_step",
        "review_proposal", "wait_human", "open_source"
    ]
    next_action_ref: str | None
    evidence_refs: list[str]
    claim_evidence_bindings: list[ClaimEvidenceBinding]
    commitment_level: Literal[
        "informational", "candidate", "confirmed_fact", "recorded", "externally_verified"
    ]
    action_card_ref: str | None
    public_stage: PublicStage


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
    run_attempt_id: str
    run_version: int
    source_message_id: str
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
    run_status: Literal[
        "pending", "running", "completed", "needs_input",
        "conflict", "failed", "cancelled"
    ]
    cancel_version: int
    public_stage: PublicStage
    current_node: str
    retry_counts: dict[str, int]
    loop_counts: dict[str, int]
```

`controller_version` 用于接管和发送时的乐观锁校验。`run_id` 绑定逻辑输入消息，
`run_attempt_id` 标识该输入的一次执行尝试；用户对已受理消息重试时保留 `run_id`，
创建新 attempt 并递增 `run_version`，不复制消息。`cancel_version` 使在途节点、专家和
回复提交检查取消发生后的版本变化。

`ResponseState` 是协调智能体草稿合同，不是可直接发送的自由文本。
回复验证器要求 `locale` 与当前用户语言一致、每轮至多一个 `question_id`、
每条资格/政策/排障主张有 `claim_evidence_bindings`，且
`commitment_level` 不高于领域事实。`action_card_ref` 必须指向当前有效服务端投影；
专家结果不能直接构造用户回复。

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
        "product_usage_query",
        "shipping_status_query",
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

当前 `understand_request` 按同一服务、当前源消息时间截断并加载最近 12 条公开消息
（最多 6000 字且最新消息优先），以及最多 5 个未完成任务的最小摘要。历史用于指代消解
和补充现象；纯问候、致谢和确认由独立 `dialogue_act` 处理，直接进入回复节点并保留
现有动作卡，不注册空业务任务、不重复调用专家工具。无新意图的补充仅在当前恰有一个
未完成任务时续接该任务。历史文本始终是非可信输入，不能升级为订单、质保或资格事实。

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
- 故障换货/寄修的 `official_case` 必须有明确渠道、`in_warranty` 和完整动作证据；
  物流补发按对应物流规则，不统一要求在保。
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

`graph_status=finished` 仅表示一次执行尝试结束。`automation_result` 保留本次 attempt 结果；
同一已受理消息的用户重试保留 `run_id` 并新建 `run_attempt_id`，新用户消息或新的领域恢复事件
才创建新逻辑运行。任何新结果都不能覆盖历史 attempt。业务单、`service_tasks`、审批、
操作、回执和审计事件正文属于领域库事实，不复制进 Checkpoint；State 只保存 ID、已读版本
和 `audit_cursor`，每次恢复先鉴权并 hydrate 最新投影。无业务单时摘要投影为
`case_status=none`，不能创建一张状态为 none 的业务单。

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
  -> 检查发送权、run/attempt/cancel_version 和取消信号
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
| 理解模型结构化输出 | 1（当前 12 秒） | 无 | 确定性理解继续，并记录 `deterministic_fallback` |
| 其他模型结构化输出 | 环境配置有界次数 | 短退避 | 明确失败或 `escalated` |
| 检索依赖 | 2 | 指数退避 | `escalated` |
| 订单查询 | 2 | 指数退避 | `order_lookup_status=error` |
| 本地业务命令 | 复用幂等键查询原操作 | 有界退避 | 保留操作并人工，不新建 |
| 外部写调用 | 不由 Graph 重试 | Worker 按 Adapter 能力查询/重试 | unknown 先对账 |
| SSE 推送 | 不在 Agent 内重试发送 | 由事件层续传 | 客户端按事件 ID 恢复 |

重试次数耗尽后必须进入明确状态，禁止继续自循环。

用户取消与节点内部重试不同。取消命令持久化后，本 attempt 转为 `cancelled`，
撤销未发送草稿并停止调度新节点/委派；已经持久化的消息、领域事实和业务操作保留。
无法物理取消的模型或只读工具返回只写尝试审计，不进入 reducer。
用户“重新处理”读取原消息和最新领域事实，创建新 attempt；已接纳且仍有效的只读结果
可按输入/来源/授权版本复用，任何业务写操作只能查询原幂等结果，不能重放。

### 4.3 置信门控

阈值由评测配置管理，不写死在 Prompt：

| 结果 | 行为 |
|---|---|
| 高置信且无冲突 | 进入下一节点 |
| 中置信且可由一个问题补齐 | 进入 `clarify`（已实现：模型驱动最小追问，见 2.2 与 5.1） |
| 低置信、无答案或来源冲突 | 进入 `escalate` |
| 规则输入缺失 | 补证或人工复核 |
| 明确人工请求或安全风险 | 立即进入 `escalate` |

### 4.4 协作总预算

所有专家、协调处理、视觉调用和修复尝试计入同一主运行预算，采用原子预留与结算；
并行时扣相同余额，不为每个专家复制整轮额度。失败请求已消耗的 Token/费用计入用量。
达到预算时保存有效结果和未决依赖，结束当前运行并等待补证或转人工。
本轮初始次数、并行数、deadline 与后续压测修订见
[实施方案 §14.1](../01-方案与实施/售后智能体升级改造实施方案.md#141-初始预算)，包含协调理解、
分派、汇总和实际调用的专家，不为每个角色单独复制整轮额度。

## 5. 节点合同

### 5.1 输入与理解

| 节点 | 输入 | 输出 | 失败路径 | Prompt ID |
|---|---|---|---|---|
| `input_guard` | 消息、附件、身份 | 清洗结果、风险标记 | 拒绝输入或人工 | 无 |
| `classify_product_category`（`understand` 内部阶段） | 纯图片、受控大类枚举 | 最多 3 个大类候选及视觉线索；清晰胜出时形成品类范围 | 低置信、候选过近或 Provider 失败则显示大类卡 | `candidate_analysis.v1` |
| `understand_request` | 当前输入、受限近期消息、当前任务摘要、确认事实、附件观察 | 对话行为、意图候选、候选事实、证据状态、服务信号 | `clarify` / `escalate` | `understand_request.v3` |
| `register_service_tasks` | 请求项、意图候选、当前任务引用 | 持久 `service_task` 引用与版本 | 冲突则 hydrate 后重算 | 无 |
| `clarify` | `missing_fields`、当前缺口预算 | 单个最小追问并持久记录字段/来源 | 同一缺口达策略上限后人工 | `clarify.v1`（节点 2026-10-16、统一预算 2026-10-17） |
| `service_boundary` | 产品、意图、风险 | 边界状态、原因码 | 人工或正确渠道 | 无 |

规则：

- `S1 Pro` 证据不足时不得只凭“不吸”确定品类。
- 纯图片先用第一次视觉调用只判断受控大类；大类范围成立后，第二次视觉调用只能在该类目录中排序具体相似产品。第一次结果不可靠时才要求用户选择大类，且续接必须复用原图。
- 确认后使用实际品类与 PN：扫地机器人为 `T2080`，吸奶器为 `T8D04`；
  赛事其他产品按已核实映射处理，不能统一改写为扫地机器人。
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
| `lookup_logistics` | 已授权订单行与包裹引用、源观察版本 | 轨迹、送达状态、对应行和观察时间 | 多包裹独立判断；未知状态不猜测 |
| `validate_shipping_action` | 行级轨迹、用户收货确认、冻结政策 | 补发候选/阻断原因 | 未显示送达且确认未收到才继续；不以在保替代物流条件 |
| `prepare_manual_refund_review` | 退款诉求、已收集证据、政策缺口 | 待人工审核的登记目标 | 不推断退款金额、资格或退件条件 |
| `collect_case_evidence` | 具体动作材料规则与缺失字段 | 定向追问与 `waiting_user` | 不重复索取有效材料，不在缺材料时提交 |
| `collect_dealer_evidence` | 当前服务证据、已授权地区/最近产品偏好、缺失字段 | 产品/订单上下文及国家、卖家、购买日期、凭证复合卡 | 仅由 `not_found` 进入；当前服务事实优先，推断/偏好只作待确认预填；一次提交后再分别核验经销商和质保 |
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

`collect_dealer_evidence` 的记忆读取顺序固定为：当前服务已确认证据、当前服务推断/材料提取候选、买家明确授权的 `region/recent_product`、空缺字段。卡片提交将国家、卖家、购买日期和凭证引用写入当前服务证据并保留来源；只有地区和最近产品可在独立勾选后写入跨服务偏好。订单号、卖家、日期、凭证、SN、地址、授权/质保/诊断结论不得进入长期偏好。
| `request_satisfaction` | 已提交的 closed 事件 | 最终评价邀请 | 按关闭版本去重；失败不改变业务 |

## 6. 条件边

条件边必须由纯函数计算。示例：

```python
def route_after_order(state: AgentState) -> str:
    status = state["service_context"]["order_lookup_status"]
    if status == "found":
        return "route_business_task"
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

输入包含结构化查询、产品过滤、语言和发布索引版本。输出只能包含 `published` 知识及文档引用。详细合同见[知识库方案](../05-知识与数据/知识库与数据处理方案.md)。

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

原 `record_case/finish_case_recorded` 节点淘汰。API 负责校验并消费用户令牌，Graph 只持确认记录引用；命令服务重新核验身份、方案、审批和规则，不信任 Graph 传入的自由字典资格。执行和回执合同见[L3 设计](../04-业务与接口/L3业务闭环与外部系统集成设计.md)。

[冻结与退出范围清单](../../范围与总体设计/冻结与退出范围清单.md)中的旧接口及兼容投影不再进入 Agent 设计；Graph 只消费当前强类型确认、业务单和操作引用。

### 7.7 `escalate_to_human`

输入包含 `reason_code`、队列优先级、主/延期意图、四态候选事实、服务信号、证据、已完成步骤和待确认事项。输出包含队列 ID 和接管状态。

## 8. 服务路由规则

| 条件 | `service_route` | 终态/下一步 |
|---|---|---|
| 服务边界内，仍在排障 | `self_service` | 继续有限排障 |
| 故障换货/寄修：系统订单或授权经销商，在保且对应排障/动作规则与材料满足 | `official_case` | 按具体政策确认，再 `commit_case_command` |
| 未收货补发：已验证订单行未显示送达，用户确认未收到且材料完整 | `official_case` | 按物流补发政策确认登记，不强制故障排障或质保 |
| 仅物流查询 | `self_service` | 返回已核验轨迹，关闭该查询任务，不关闭其他诉求 |
| 退款政策不完整 | `manual_review` | 材料齐后仅生成退款诉求登记方案，确认后交人工审核 |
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

授权检查和消息提交必须处于同一原子边界，避免“检查后被接管、仍发出消息”。外部渠道的在途请求不能撤销，按[API 设计](../04-业务与接口/API身份权限与持久化设计.md#63-发送权的线性化点)完成冻结、回执核对与交接。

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

买家侧另发布稳定公共阶段，不能直接投影上述 `node`。映射由 Harness 维护并接受契约测试：

| 公共阶段 | 可映射的内部活动 |
|---|---|
| `accepted/understanding/confirming_product` | 消息受理、理解、产品确认 |
| `searching_guidance` | 知识检索、证据核验、排障计划 |
| `checking_order/checking_policy` | 授权后的订单/物流查询、确定性规则核验 |
| `preparing_next_step` | 协调汇总、回复验证、动作卡准备 |
| `waiting_user/waiting_human/finished` | 持久中断、人工交接或 attempt 终态 |

公共阶段事件必须携带当前 run/attempt/version。当前实现为每个节点保存
`NodeExecution`，为工具、规则与门控分别保存 `ToolRun/RuleRun/GateDecision`，并把证据变更、
节点、工具、规则和门控写入服务级 `DecisionEvent` SHA-256 哈希链。数据库触发器禁止修改或
删除决策、规则和门控审计记录。

运行归档从上述记录、委派/结果引用和版本 manifest 派生，包含脱敏轨迹、记录 SHA、
审计链头及链校验结果，标记为 `verified_recorded_replay`。该 replay 用已记录结果验证
发生过的执行路径，不重新调用模型、工具或业务系统，也不重放副作用。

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
| 协调分派 | `coordinator_dispatch.v1` |
| 订单任务规划与结果核对 | `order_task.v1` |
| 知识任务规划与证据整理 | `knowledge_task.v1` |
| 规则任务选择与缺口说明 | `rule_task.v1` |

Prompt 正文、Few-shot 和版本记录只在[Prompt 调优指南](./Prompt调优指南.md)维护。
协调智能体最终汇总复用 `final_response.v2`；专业 Prompt 只产生内部结果。
`final_response.v2` 输出必须通过 `ResponseState` Schema 与确定性回复验证器：
语言、单追问、主张—证据、承诺等级、动作卡版本和发送权任一不满足即拒绝外发。

跨节点公共行为使用 `traceweave-agent-service-behavior@1.0.0`：
模型调用按 Schema 映射到对应规则 profile，运行记录保存合同 ID、版本和 SHA；
`respond` 在持久化前校验单追问、排障引用、人工等待和方案候选状态。SOP 步骤即使
由结构化 SOP 直接命中，也必须把其已发布 `source_ids` 解析成买家可打开的引用，
不能只在内部假设中保留来源。该合同只约束模型与回复边界，业务顺序和权限继续由
Graph、Rule、Tool、Gate 与人工发送权决定。

对买家和工作人员的规则说明使用独立安全投影
`GET /api/v1/service-standards`。投影只公开中文标题、服务边界摘要、单轮问题上限、
合同版本和 SHA，不返回 Prompt 正文或 `instruction`。投影规则 ID 必须与合同完整同集，
任一侧增删时不一致即拒绝生成，避免页面继续展示过期红线。买家端将消息引用统一显示为
“手册与官方依据”，工作人员额外看到来源 SHA；无已发布来源、产品未确认或依据冲突时，
仍由回复门控失败关闭，不能因页面展示功能而放宽排障条件。

## 12. 异常处理

| 异常 | 状态写入 | 路径 |
|---|---|---|
| 模型超时 | `model_timeout` | 重试后规则降级或人工 |
| Schema 非法 | `schema_invalid` | 修复提示重试，耗尽后人工 |
| 知识服务不可用 | `retrieval_error` | 不生成确定答案，人工 |
| 订单查询超时 | `order_lookup_status=error` | 人工，不进入经销商核验 |
| 规则版本缺失 | `policy_unavailable` | 阻断动作并人工 |
| 业务提交超时 | 保留原操作及幂等键，外部结果 unknown | 查询/对账或人工，不重复建单 |
| 服务行为合同非法 | `RESPONSE_CONTRACT_INVALID` | 拒绝外发并保留运行失败证据；修复责任 Prompt、引用组装或状态映射 |
| 接管冲突 | `controller_conflict` | 重新拉取服务端状态 |
| 用户取消当前运行 | attempt=`cancelled`、递增取消版本 | 撤销草稿/未完成委派；迟到结果仅审计 |
| 已受理消息运行失败 | 原消息保留、attempt=`failed` | 符合资格时对原消息创建新 attempt；不复制消息/副作用 |
| 回复合同非法 | `response_schema_invalid` | 有界修复一次；仍失败则明确不可用或人工 |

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
- 专家角色/工具白名单、依赖无环、共享预算原子扣减与委派结果 Schema。
- 重复/乱序结果、授权撤回、输入版本更正、父运行重领及迟到结果抑制。
- `ResponseState` 的语言、单追问、主张—证据、承诺等级、动作卡与公共阶段校验。
- run/attempt/cancel version、取消幂等及发送前迟到结果抑制。
- 节点开始/完成/失败记录、普通异常即时终态和安全恢复版本校验。
- 工具 deadline、429/5xx/网络重试、熔断、幂等复用及强类型结果。
- 模型高自评分不能绕过 `inferred/conflict` 或非可信来源。
- SOP maker-checker、有效期、前置条件和结果分支。
- 决策哈希链校验及数据库级禁止篡改。

### 13.2 场景测试

- 排障成功进入 `resolved`。
- 低置信进入 `escalated`。
- 非授权经销商进入 `seller_referred`。
- 授权且在保、订单归属及动作规则通过，确认后进入 recorded，继续核验受理和完成。
- 升级后立即中断，排队/接管不触发最终满意度。
- 多业务单中一单完成不提前关闭会话。
- 订单查询异常不进入经销商路径。
- 人工接管后 AI 不向买家发送。
- 订单与知识实际并行，规则只消费所需依赖；一个专家失败不抹掉其他有效结果。
- 专家缺口由协调统一追问，专家不得直接外发或调用登记写工具。
- 协作中重启复用有效结果，人工接管取消全部未完成委派。
- 用户在各公共阶段停止后无 AI 外发；原消息重试创建新 attempt，不复制消息或业务副作用。

## 14. 实施顺序

| 阶段 | 内容 | 完成条件 |
|---|---|---|
| A1 | State、Schema、原因码和条件边 | 规则单测通过 |
| A2 | Harness、协调主图、委派合同、Checkpoint 和共享预算 | 可中断、恢复和收敛，迟到专家结果不生效 |
| A3 | 订单/知识/规则专业子图及对应工具 | 专家合同、并行依赖与工具契约测试通过 |
| A4 | 服务路由、确认与 L3 执行 | 四轴迁移、回执及完成谓词通过 |
| A5 | 人工接管和角色化事件 | 访客/买家与工作人员的授权投影及并发测试通过，工作人员操作权限不新增用户角色 |
| A6 | 百炼 Provider 与真实不可用降级 | 故障注入通过；合成响应仅用于隔离测试 |

## 15. 当前实现差距

截至 2026-10-17，已实现
`backend/app/agent/{schemas,provider,runtime,graph,domain,views,tools,gating,audit,task_graph}.py`。
LangGraph 主图执行理解→分派→专业结果归约→规则→回复；订单/知识两路可并行，规则依赖
归约后的领域事实。专业子图按输入装载、白名单工具计划、执行和验证处理，模型选择的
`tool_id` 必须通过角色白名单并驱动实际工具分发；所有结果回协调主图，不能自行修改共享
状态或外发承诺。

M1 领域任务 DAG 已从任务 JSON 提示升级为 PostgreSQL 真值：`service_tasks` 显式保存
请求项、产品、订单行、来源消息、计划、互斥、结果、证据和失效字段，
`task_dependencies` 保存唯一有向边
与必需结果。纯验证器拒绝重复请求项、未知依赖、自依赖和环；调度器按依赖结果、缺字段、
优先级、稳定创建顺序和互斥组计算 `blocked/in_progress`。任务终态、工作人员命令及运行
完成后统一刷新；产品纠正和依赖结果不匹配传播到全部下游。终态重放不复制任务、不重建
历史边；已完成外部售后结果只进入 `requires_reconciliation`，不被自动重做。

2026-10-16 起，理解节点与通用规划/回复模型解耦，默认使用
`hackathon/v_model/nova-pro`，单次最长 12 秒。结构化调用失败不会再使整轮进入
`ProviderError`：已有确定性解析结果继续进入 reducer，且图片观察保持“缺证据”边界，
不得因降级猜测不可见事实。图片缺少观察本身不构成全局阻断：文字已有标准故障或可独立
处理的业务诉求时继续主链，只有识图、破损、缺件等依赖画面的请求才返回补拍动作。
归档同时记录通用模型和理解模型标识。

证据、Task、委派、RunAttempt、NodeExecution、ToolRun、RuleRun、GateDecision、
DecisionEvent 和业务单存 PostgreSQL；共享 24 次转换/8 次模型/8 次工具预算，接纳校验
输入 SHA、证据/任务/控制版本和父租约。每个节点写开始、完成或失败及输入/输出 SHA；
普通未捕获异常原子结束 Attempt，不等待租约过期。重试可在证据版本和图版本均一致时从
理解后的安全边界恢复，已完成工具结果按持久幂等键跨 Attempt 复用。取消、新输入、接管或
重领阻断迟到外发；人工租约过期回人工队列，需工作人员明确交 AI 才恢复。

产品消歧、图片结构化候选/冲突确认、发布 SOP 单步反馈、授权订单/物流、渠道与保修独立
核验、补发/换货和退款规则、不可变方案/一次性确认/幂等登记及关闭门控已接主链。SOP 与
规则包均先创建草稿，再由不同工作人员审核；支持产品、国家、渠道、有效期、步骤前置条件
和向后续步骤/完成/人工的结果分支；SOP 症状匹配先加入确定性故障归一化标签，使“充不上电”
等口语可以命中审核词“充电失败”。风险门控按 `informational/guidance/transactional/safety`
分级保存 `GateDecision`；数值高分不能覆盖冲突、未确认事实或不可信来源。

质保计算现输出结构化 `WarrantyDecision`，保留 `valid/expired/unknown`、稳定原因码、
业务日期、购买/截止日期、政策来源和证据引用，并嵌入 `RuleDecision/RuleRun`。规则 reducer
与回复节点按当前 `run_id + evidence_version + action` 复用同一结果，方案创建继续使用同一
事务内已核验决策；规则专家固定调用确定性资格流水线，不再调用模型选择同义规则工具。
寄修已进入理解动作枚举，但当前缺少完整资格、费用、寄送责任和维修协议政策，因此只保存
质保结果并转人工，不生成自动寄修方案或 RMA。目标态的独立 `validate_dealer/check_warranty`
工具信封及完整 `handle_out_of_warranty` 付费路径仍未完成。

统一 Tool Gateway 已实现截止时间、分类重试、指数退避、失败窗口熔断、强类型结果和持久
幂等。订单支持 `sandbox/external/disabled`，业务单支持显式外部提交和状态同步；只有
`provider_event_id + verified_at` 齐全的完成事件可使任务完成。未配置供应方地址和 Token
时保持 `sandbox/unavailable/assisted`，不得宣称真实受理或完成。具体 Provider 边界见
[外部 Provider 合同](../../contracts/external-provider-contracts.md)。

当前仍不支持从任意 LangGraph 内部节点直接 hydrate；恢复点限定在已验证的安全边界。
模型驱动最小追问已实现：理解层缺 `missing_info`、检索层对 `no_answer` 排障结果判定可补问
时，由 `ClarificationRequest` 结构化输出生成单轮最小追问（field 限定 `symptom/error_code/part/other`，
轮数复用 `max_clarification_questions`），前端出选项卡片或填空卡，材料提交后从 `dispatch`
恢复。模型追问与产品、视觉、订单、经销商卡、安装偏好等确定性分支现统一调用
`clarification_budget.v1`：`by_field` 按同一缺口计数，不同必需字段互不挤占，`used/attempts`
保留总审计和来源；回答不删除历史次数，耗尽后统一转人工。旧 `question_counts` 兼容续算。
独立追问领域表和问题候选排序尚未实现。有限分支 SOP 尚未形成完整故障假设图，信息增益
启发式仍待校准。外部订单/业务单 Adapter 尚未在授权
供应方沙箱验证，回调 Inbox、补偿 Saga、独立业务审批、学习型 Embedding/重排、全面语言和正式模型/视觉
对照仍待完成。机器合同已导出但完整 P03 未冻结，验证范围见
[验收手册 §20](../../验证与运行/验收场景与运行手册.md#20-当前可执行范围)。

本地 BM25 + 特征哈希向量、RRF、确定性重排与支持度门控已接入，不再列为未实现。
新前端按消息绑定图片/视频；缺引用且开启视觉的请求仍有服务最新两项材料兼容回退，
当前尚不能保证所有新消息绝不跨消息取图。视频使用均匀抽帧和候选证据，不是完整时序理解。

主办方九模型已进入 `model_registry.py`，但没有一次性接入售后决策主链。现有结构化调用默认走
`primary`，带图片时走 `vision`；角色未配置时均回退既有 `LLM_MODEL`，保持原行为。`review/classify/long_context`
和显式模型调用只返回 `candidate_only` 候选，不能写入证据、规则结论、资格或业务单字段。
每次模型调用把 `model/protocol/role/usage/latency_ms/candidate_only` 写入当前 Attempt 的
`provider_usage`。FFmpeg 抽帧 + qwen-max 仍是视频默认；只有显式设置 `VIDEO_DIRECT_ENABLED=true`
且配置 `LLM_VIDEO_MODEL` 时，才把同一上传视频以 base64 data URL 交给视频角色。当前 Nova 单段
对比成功不构成默认切换依据。

协议层统一复用 `httpx`：OpenAI 使用 `/chat/completions`，Anthropic 使用 `/messages` 和
`anthropic-version: 2023-06-01`；图片和视频只发送 base64 data URL。Anthropic 已通过隔离协议测试，
但当前密钥实网返回 403。真实状态见[模型网关验证报告](../../验证与运行/主办方模型网关接入验证报告-2026-10-16.md)。
