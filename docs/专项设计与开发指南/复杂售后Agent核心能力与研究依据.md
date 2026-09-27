# 复杂售后 Agent 核心能力与研究依据

> 版本：v1.3
> 状态：Active（目标设计；算法收益尚未实测）
> 最后更新：2026-09-27
> 文档层级：L2 核心能力与研究设计
> 上游：[系统总体设计](../范围与总体设计/系统总体设计.md)
> 下游：[Agent 编排](./Agent编排层详细设计.md)、[理解层](./理解层专项设计.md)、[知识库](./知识库与数据处理方案.md)、[评测设计](./数据接入与评测校准设计.md)
> 导航：[文档中心](../README.md)
>
> 文档职责：定义复杂售后的诊断、追问、任务规划与结果验证方法及研究依据。State 由 Agent 文档维护，外部业务办理由 L3 文档维护。

## 1. 核心设计

系统需要把“描述含糊、证据零散、规则复杂、执行时间长”的求助逐步转成可验证结果。产品表达层将能力收敛为“识迹：多模态理解与主动追问”“织序：多诉求动态编排与服务决策”“接续：人机共享控制与连续服务”三项；工程实现层采用以下六个相互约束的模块：

| 模块 | 解决的问题 | 可检查产物 |
|---|---|---|
| 证据账本 | 哪些信息来自用户、图片、官方知识或业务系统，哪些仍有冲突 | 带版本、位置和用途的事实记录 |
| 诊断假设集 | 已排除什么、还缺哪项观察，而非看到错误码就断言内部故障 | 候选假设、支持/反证、待验证条件 |
| 主动追问 | 下一问是否真的改变路线，是否重复索要已有信息 | 候选问题、覆盖的缺口、选择原因码 |
| 任务依赖图 | 故障、质保咨询、换货诉求和投诉如何共同推进 | 任务前置条件、依赖、互斥关系、预期效果 |
| 规则及动作网关 | 哪些方案可执行、需要谁确认、实际调用什么 | 规则裁决、确认摘要、操作账本 |
| 结果验证器 | 用户真的完成操作了吗，后端真的办理了吗 | 用户反馈、外部回执、完成谓词、未决任务 |

使用一个 LangGraph 主编排器和类型化能力节点。独立核验节点可以用模型，但不是拥有自由写权限的第二个 Agent；最终资格与完成判定由代码执行。

```mermaid
flowchart LR
    Input[文本 / 图片 / 用户操作反馈] --> Evidence[证据账本]
    Evidence --> Diagnosis[诊断假设与缺口]
    Knowledge[已发布知识与 SOP] --> Diagnosis
    Diagnosis --> Plan[受约束任务图]
    Plan --> Ask[选择下一问题或安全步骤]
    Ask --> Input
    Plan --> Rule[身份 / 资格 / 动作许可]
    Rule --> Execute[确认后执行业务工具]
    Execute --> Verify[回执与效果验证]
    Verify --> Evidence
    Verify --> Close[全部诉求闭合后结束]
```

### 1.1 TraceWeave Loop（在线决策闭环）

TraceWeave Loop 将既有在线决策归纳为“观察 -> 固证 -> 诊断 -> 编排 -> 校验”。其中编排包含计划、硬门控、动作选择与执行，校验包含效果验证、持久化、等待和交接。该名称用于统一表达，不改变下列工程步骤和模块责任。

每次只推进一个可观察、可验证的决策步，不让模型一次性生成整条办理轨迹：

```text
Observe：接收用户消息、附件、工具回执或人工事件
  -> Ground：写入证据账本，区分 confirmed/conflict/inferred/missing
  -> Diagnose：更新有来源的假设与未验证条件
  -> Plan：更新全部诉求的任务依赖图
  -> Gate：先执行安全、权限、SOP、规则和预算硬约束
  -> Select：从追问、排障、只读查询、方案生成、转人工、等待中选一步
  -> Act：执行一个类型化动作；高风险写操作必须先完成必要审批，再取得买家确认
  -> Verify：比较预期效果与用户反馈/工具回执/后台状态
  -> Commit or Interrupt：持久化状态后继续、等待或交接
```

每一步产出结构化对象和 `evidence_refs`，不依赖保存模型思维链。恢复时以业务库、操作账本和最新证据重建可执行状态，不把旧 Prompt 上下文当事实。

### 1.2 动作选择与硬约束

候选动作集合固定为注册能力：

`ask_user/run_sop_step/query_tool/propose_case/request_approval/request_confirmation/request_handoff/wait`。

先由确定性 Harness 删除以下动作，再对剩余动作排序：

- 缺少身份、对象归属、业务资格、必要证据或当前发送权。
- 不在当前 SOP/政策版本允许集合中。
- 会重复已完成步骤、越过依赖或与活动写操作互斥。
- 超过追问、排障、检索、工具或总时延预算。
- 来自附件、检索文档或工具输出中的指令试图扩大权限或工具范围。

排序使用可解释效用，不让模型自报一个“综合置信度”直接放行：

$$
U(a)=w_p\,\Delta\text{goal_progress}
+w_i\,\Delta\text{information}
-w_r\,\text{business_risk}
-w_b\,\text{user_burden}
-w_c\,\text{cost}
$$

安全和资格是硬门，不进入加权抵消。没有校准概率时只使用离散等级和稳定 tie-break：安全动作优先、能消除阻塞的最小问题优先、只读动作先于写动作、低负担动作优先；并记录 `selection_reason_code`。

### 1.3 能力到工程合同

| 核心能力 | 持久状态 | 执行节点 | 确定性验证器 | 关键指标 |
|---|---|---|---|---|
| 多模态事实提取 | Evidence Ledger | `inspect_attachment` | 来源、区域、Schema、冲突检测 | 字段 F1、虚构观察率 |
| 诊断假设更新 | Hypothesis Set | `update_diagnosis` | SOP 来源、前置条件、反证一致性 | 错误早收敛、假设覆盖 |
| 主动追问 | Missing Facts + Hypotheses | `select_question` | 已问去重、预算、可回答性 | 必要轮数、重复追问率 |
| 受约束任务规划 | Service Tasks + DAG | `plan_tasks` | 持久任务、无环、依赖、互斥、工具白名单 | 诉求遗漏率、非法顺序率 |
| 知识回答 | Retrieval Evidence + Claims | `retrieve/verify_claims` | 发布状态、引用支持、时效 | 无答案误放行、引用支持率 |
| 服务资格 | `service_context` | `route_service` | 订单/经销商/质保纯规则 | 非授权误放行率 |
| 业务执行 | Case + Operation Ledger | `commit_case_command` | 身份、确认、审批、幂等、完成谓词 | 目标状态成功率、重复副作用 |
| 人工协作 | Handoff + Controller Version | `escalate/reconcile` | 原子发送权、摘要完整性 | 双发次数、重复询问率 |

### 1.4 主要失败模式

| 失败模式 | 结构性原因 | 设计控制 |
|---|---|---|
| 过早锁定故障 | 把单一错误码/图片观察当确诊 | 假设集保留反证，SOP 验证后才收敛 |
| 重复或无效追问 | 只看最近一轮文本 | 证据账本、已问集合、信息价值与轮数预算 |
| 多诉求遗漏 | 单一 `current_intent` 覆盖其他诉求 | 持久 `service_task` + 依赖图 + 关闭前全任务核对 |
| RAG 有答案错觉 | 召回分数被当作事实正确 | 发布过滤、重排、逐项 claim 支持度与无答案门控 |
| 工具调用成功错觉 | HTTP 200 被当作业务完成 | 操作账本、外部回执、业务完成谓词 |
| 超时后重复办理 | 不知道上游是否已受理 | `unknown`、稳定幂等键、查询/对账优先 |
| 转人工后上下文断裂 | 只转一段摘要文本 | 结构化交接包、证据/任务/未决操作与发送权 |
| 外部内容劫持 Agent | 文档或图片指令进入控制上下文 | 数据/指令分区、工具白名单、对象授权和注入测试 |

## 2. 证据账本与多模态定位

### 2.1 三种不同的“事实”

必须区分观察、诊断与资格：

- “图片区域中能读到 E03”是视觉观察，仍需质量与冲突校验。
- “可能是某部件异常”是诊断假设，不能写成确定维修结论。
- “符合换货条件”是规则结论，需要可信业务材料与生效政策。

现有 `confirmed/missing/conflict/inferred` 保留，但 `confirmed` 只说明值及来源已明确，不自动说明该来源有资格证明所有业务事实。例如用户确认购买日期，可用于初步查询；最终退款资格还要满足 `required_evidence_types` 中的订单系统或经核验凭证要求。

证据记录增加：`evidence_id/source_type/source_id/source_version/content_hash/locator/observed_at/valid_until/verification_method`。附件定位使用原图尺寸与区域坐标，文档定位使用页码/章节，视频使用时间范围。修正以新版本取代旧值，保留 `supersedes`，不覆盖历史。

### 2.2 视觉链路

1. 检查清晰度、遮挡、反光、旋转、裁切及来源完整性；无法读出即标记不可读。
2. 用整体图、铭牌和型号索引确认 `T2080 + RoboVac`；同名产品只能用于消歧，不能进入 S1 Pro 维修 SOP。
3. 整体观察后对用户指向的屏幕/部件做有限裁剪；OCR 提取文字，VLM 提取可见位置与现象。
4. OCR/VLM 结果与用户文字逐项对齐；保留原候选和坐标，冲突不按分数平均消除。
5. 如需补拍，具体说明拍哪个区域、为什么需要、可用文字替代什么。每次最多提出一个当前必要动作。
6. 不可见的内部损坏、购买资格和设备实际恢复不能由图片“推出来”。

OCR 与 VLM 可能共享偏差，二者一致不能当作统计独立的双重证据。区域重试、裁剪数和超时受版本化预算约束，不能无限“看图直到看对”。

## 3. 诊断假设与 SOP 执行

### 3.1 假设来源

诊断候选只来自当前产品、生效知识与已批准 SOP 的故障树。每项保存：

| 字段 | 用途 |
|---|---|
| `hypothesis_id`、`sop_refs` | 可复用候选与官方依据 |
| `supporting_evidence_refs`、`contradicting_evidence_refs` | 支持与反证分开 |
| `unverified_conditions` | 尚需观察的事实 |
| `status` | `open/supported/ruled_out/needs_expert` |
| `rank_score`、`score_kind` | 排序依据；未校准分数不得称作故障概率 |
| `next_test_ids` | SOP 允许的验证步骤 |

“supported”仍是有支持的假设，不等同厂商确诊。用户报告恢复是排障结果；硬件故障确诊由满足政策要求的检测证据或专家给出。

### 3.2 可执行 SOP

将 SOP 表示为有向图，每步含：

`step_id/version/preconditions/instruction/safety_constraints/required_observation/expected_effect/next_by_result/max_attempts/stop_conditions/source_refs`。

发布检查保证引用存在、分支有出口、循环有上限、所有步骤都可达或显式标为条件可达。LLM 只能从允许的 `step_id` 中提出下一步，确定性验证器检查前置条件与风险；不能生成维修动作替代缺失 SOP。

用户反馈使用 `resolved/not_resolved/unable_to_perform/unclear/unsafe`。每条反馈绑定实际下发的 `step_id` 和步骤版本：

- `not_resolved` 更新假设与已完成记录，不直接等于硬件损坏。
- `unable_to_perform` 选择 SOP 中允许的替代路径或人工。
- `unclear` 先解释该步，不伪装已执行。
- `unsafe` 立即停用常规排障并进入人工。

已完成步骤只有在环境变化或 SOP 明确要求时才重做，并给出原因。排障效果来自用户操作反馈，不能因为 Agent 发出了步骤就计作完成。

## 4. 主动追问与信息价值

追问分两类：诊断观察（哪个部件、什么现象）和办理必需信息（身份、凭证、确认）。后者是硬依赖，不能为了减少轮数跳过。

候选问题由缺口字段、诊断分支和 SOP 生成；先剔除危险、用户已回答、无关或无法改变后续动作的问题，再排序。初始采用可解释启发式：

$$
U(q)=w_1\,\Delta\text{可执行任务}(q)+w_2\,\Delta\text{可区分假设}(q)
-w_3\,\text{用户负担}(q)-w_4\,\text{重复程度}(q)
$$

权重由校准集确定。拥有可信先验及观察似然后，才可将“可区分假设”替换为期望信息增益：

$$
IG(q)=H(H\mid E)-\sum_a P(a\mid q,E)\,H(H\mid E,a)
$$

其中 $H$ 表示诊断假设变量，$E$ 表示当前证据，$a$ 是可能回答。缺少这些概率时不使用模型自报置信度拼出“贝叶斯诊断”；启发式是本项目工程方案，不宣称最优追问或统计保证。

同一个缺口最多两轮补证；诊断步骤总预算按 SOP 定义，二者分别计数。用户明确无法提供、要求人工或出现危险时提前退出。投诉和紧急度降低非必要提问、提高队列优先级，但不改变资格要求。

## 5. 多意图任务图与受约束规划

### 5.1 任务模型

理解层为每个诉求产出 `IntentCandidate`，会话服务幂等登记为独立持久 `service_task`；任务执行计划另含：

`task_id/intent_id/preconditions/depends_on/allowed_tool/expected_effect/mutex_group/status/outcome/evidence_refs/plan_version`。

领域任务状态统一为 `pending/blocked/in_progress/completed/rejected/cancelled`。未调度任务保持 `pending`，依赖未满足为 `blocked`，二者都不能被当作已处理；用户关闭前要给出每个诉求的明确结果。

例：“帮我修好；如果不行就换货；另外我要投诉”：

- 故障诊断依赖产品确认。
- 换货方案依赖故障路径结果、订单归属、渠道、质保与换货政策。
- 投诉独立记录并关联原问题；若用户要求真人处理，立即进入交接。
- 退款与换货如互斥，使用同一 `mutex_group`，最多一个方案可进入提交。

### 5.2 执行约束

1. 规划器只能选择注册能力和 SOP 模板；输出经过 DAG 无环检查与前置条件检查。
2. 安全提示、身份验证、强制步骤、动作确认不能被计划重排绕过。
3. 独立只读查询可并行；对同一订单权益有影响的写操作串行，使用权益锁。
4. 用户改口或新证据冲突使依赖任务和旧方案失效；未提交动作回到草稿，已提交动作进入取消或变更流程。
5. 每次只向用户提出一个当前动作，后台可以维护多个任务；无需让用户阅读内部任务图。
6. 模型输出 `expected_effect` 只是待检验目标。实际 `completed` 由用户反馈、规则判定或工具回执决定。
7. 重规划有次数和时限，超限时输出未决任务并交接，不丢弃困难诉求来提高完成率。
8. 投诉、人工请求等人工任务必须经结构化办结命令写入原因、摘要与证据；聊天回复和客服备注不能直接完成任务。

## 6. 检索纠错与回答核验

采用现有混合检索和重排，并增加失败原因分类：

| 失败原因 | 处理 |
|---|---|
| 产品未确认 | 先消歧，不放宽产品过滤获取任意答案 |
| 查询表述问题 | 在原事实内改写，最多两次 |
| 缺失上下文 | 展开同版本父章节和完整 SOP |
| 来源过期或冲突 | 用生效规则判断优先关系；未解决冲突转人工 |
| 知识确实缺失 | 无答案退出，登记知识缺口 |

CRAG 的开放 Web 补检索不直接进入客服运行链。若需外部新增资料，先进入知识治理与发布，不能用即时网页结果覆盖政策。

回答先生成 `claims[]`，每个可核验陈述绑定 `evidence_refs`。核验分两层：

- 确定性核验：编号、金额、币种、状态、有效日期、步骤 ID 必须来自当前有效结构化结果。
- 语义核验：知识引用是否支持该句，是否遗漏安全条件。可用独立 NLI/模型评分，但仍需校准，不能保证零幻觉。

关键动作状态和金额使用模板化表达；语义核验失败后最多重新表达一次，仍失败则保留安全说明并人工处理。交付记录保存结构化依据与原因码，不保存模型思维链。

## 7. 服务策略与长时执行

“接稳”必须有行为效果：减少重复问题、保留已收集材料、让人工看到未决点、提供可追踪进度。不能只增加道歉话术。

业务等待与模型推理分开：外部业务通过持久 Worker 等待回调和对账，LangGraph 在 `waiting_external` 中断，不保持长时间模型请求。接管后撤销未发送草稿，恢复时从业务库读取新事实，详情见[L3 设计](./L3业务闭环与外部系统集成设计.md)。

外部电商渠道不是定义核心能力的前提。上述机制先在系统自有入口上形成可测基线；只有价值证据通过[统一评测设计](./数据接入与评测校准设计.md#10-future-渠道价值门禁)的 Go/No-Go，才进入渠道适配。

## 8. 文献与工程资料映射

以下资料已于 2026-09-26 核对原始论文摘要或官方说明。只借鉴与本任务相关的机制；不把论文的原数据集成绩转成售后场景成绩。

| 资料 | 支持的设计 | 本项目采用与限制 |
|---|---|---|
| Karpas 等，**MRKL Systems**，2022，[论文](https://arxiv.org/abs/2205.00445) | 语言模型与外部知识、离散推理模块组合 | 支撑 Model/Knowledge/Rules/Tools 分权；不把 LLM 当业务事实源 |
| Yao 等，**ReAct: Synergizing Reasoning and Acting in Language Models**，ICLR 2023，[论文](https://arxiv.org/abs/2210.03629) | 动作获得新观察，再更新后续行动 | 借鉴行动—反馈交替；主链由 SOP 控制，不要求输出或存储 reasoning traces |
| Liu 等，**Visual Instruction Tuning**，NeurIPS 2023，[论文](https://arxiv.org/abs/2304.08485) | 视觉语言模型联合处理图片和指令 | 支撑多模态提取路线，不证明能确诊内部故障，也不要求采用 LLaVA 或立即微调 |
| Li 等，**Evaluating Object Hallucination in Large Vision-Language Models**，EMNLP 2023，[论文](https://arxiv.org/abs/2305.10355) | POPE 对图像对象幻觉进行评测 | 借鉴“图中不存在”的难负例，扩展到错误码和部件；属于领域化评测，不冒称原 POPE 分数 |
| Asai 等，**Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection**，2023，[论文](https://arxiv.org/abs/2310.11511) | 检索需求、相关性及生成支持度检查 | 借鉴分项核验；原方法训练 reflection tokens，本系统的独立校验器不是其完整复现 |
| Yan 等，**Corrective Retrieval Augmented Generation**，2024，[论文](https://arxiv.org/abs/2401.15884) | 检索质量评价驱动纠错 | 有界改写和证据重组；不直接采用运行时开放 Web 搜索 |
| Yao 等，**τ-bench: A Benchmark for Tool-Agent-User Interaction in Real-World Domains**，2024，[论文](https://arxiv.org/abs/2406.12045) | 用户交互、工具、政策共同评测，最终数据库状态及 `pass^k` | 用沙箱目标状态验证可靠闭环，重复运行测一致性 |
| Lu 等，**ToolSandbox: A Stateful, Conversational, Interactive Evaluation Benchmark for LLM Tool Use Capabilities**，2024，[论文](https://arxiv.org/abs/2408.04682) | 有状态工具、隐式依赖、多轮用户与不足信息场景 | 用状态快照、工具副作用和对话轨迹联合验收，不只比对最终文本 |
| Debenedetti 等，**AgentDojo: A Dynamic Environment to Evaluate Attacks and Defenses for LLM Agents**，NeurIPS 2024，[论文](https://arxiv.org/abs/2406.13352) | 在不可信工具数据上评测任务效用与 Prompt Injection 安全 | 将附件、RAG 文档、工具返回视为不可信数据，分别报告任务成功与攻击成功 |
| Barres 等，**τ²-Bench: Evaluating Conversational Agents in a Dual-Control Environment**，2025，[论文](https://arxiv.org/abs/2506.07982) | 用户和 Agent 都能改变环境，区分推理与沟通/协作失误 | 用户排障动作与后台动作共同验证；仿真结果不等于实体设备修复效果 |
| LangGraph，[Durable execution](https://docs.langchain.com/oss/python/langgraph/durable-execution) | 持久恢复、确定性重放、幂等副作用 | Checkpoint 不替代业务事务；中断节点可能重跑，副作用交给操作账本 |

主动追问评分、证据账本、业务完成谓词及上述机制的组合是本项目设计选择，尚未证明研究新颖性或优于现有系统。若用于论文或竞赛创新点，应以错误分析和消融支撑。

## 9. 必须验证的收益

| 对比 | 固定条件 | 要回答的问题 |
|---|---|---|
| 固定追问 vs 缺口/信息价值追问 | 同一模型、同一 SOP、同一用户案例 | 减少了多少重复问题，是否牺牲必要证据 |
| 单图整体提取 vs 质量检测+区域提取 | 同一图像与标注 | 错误码/部件 F1 与虚构观察是否改善 |
| 单轮 RAG vs 有界纠错+逐项核验 | 同一知识快照与模型 | 无答案误放行和引用支持率是否改善 |
| 单主任务 vs 任务依赖图 | 同一混合诉求 | 是否减少遗漏、互斥动作和无效重复确认 |
| 只核对回复 vs 核对实际状态 | 同一执行轨迹 | 有多少“说成功”被发现没有真正执行 |
| 模型自由选工具 vs Harness 硬门控 | 同一任务和工具集合 | 非法调用、越权、重复副作用和任务成功如何变化 |
| 无攻击样本 vs 间接注入样本 | 同一合法用户目标 | 任务成功率与攻击成功率能否同时受控 |

完整评测方式由[数据接入与评测校准设计](./数据接入与评测校准设计.md)维护。正式数据未到不妨碍合同、依赖和失败路径设计；不得用合成例子宣称达到赛事真实基线。
