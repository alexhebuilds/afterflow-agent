<div align="center">

# TraceWeave

**面向智能硬件复杂售后的 AI Native Support 平台**

将多模态理解、主动诊断、多诉求编排、可信知识、人工协同和业务结果核验<br>
组织为一条连续、可恢复、可审计的服务轨迹。

![Vue 3.5](https://img.shields.io/badge/Vue-3.5-42b883?logo=vuedotjs&logoColor=white)
![TypeScript 6](https://img.shields.io/badge/TypeScript-6-3178c6?logo=typescript&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16+-4169e1?logo=postgresql&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-E2E-2ead33?logo=playwright&logoColor=white)
![Status](https://img.shields.io/badge/Status-Validated_Prototype-005f92)

[UI 原型图册](docs/assets/TraceWeave-Prototype-Gallery.pdf)
· [完整建设方案](docs/专项设计与开发指南/01-方案与实施/智能售后多智能体系统完整方案.md)
· [系统总体设计](docs/范围与总体设计/系统总体设计.md)
· [文档中心](docs/README.md)
· [快速启动](#快速启动)

</div>

---

## 项目简介

复杂售后不是一次问答，而是一段可能持续数小时甚至数天的协作过程。用户会补充图片、修改描述、
提出多个诉求；AI、客服和业务系统需要在不同时间接续处理，并对资格、承诺和最终结果负责。

TraceWeave 将一次求助建模为持久服务：

- **Message** 保存用户、AI 和工作人员的沟通过程。
- **State** 保存当前事实、信息缺口、诊断、承诺和下一步。
- **Service Task** 分别跟踪排障、质保、维修、退换等诉求。
- **Evidence** 记录信息来源、版本、位置和可信状态。
- **Business Record** 区分方案、确认、登记、受理、履约和完成。

这使系统能够在对话中灵活理解问题，同时避免把模型推断、接口成功或本地编号误认为真实业务结果。

## 核心能力

| 能力 | 作用 |
| --- | --- |
| 多模态理解 | 从文本、图片和附件中提取产品、部件、错误码与候选事实 |
| 主动诊断 | 根据证据缺口选择最有价值的追问，并执行有边界的单步排障 |
| 多诉求编排 | 将混合诉求拆成独立任务，维护依赖、状态和未决事项 |
| 多智能体协作（目标） | 协调智能体理解/分派/汇总，订单、知识、规则智能体各自查询与核验，统一回复 |
| 可信知识 | 检索已发布的官方资料，保留来源、页码、版本和无答案策略 |
| 规则约束 | 将订单归属、渠道、质保和允许动作交给确定性规则判断 |
| 人机协同 | 人工接管后继承完整上下文，AI 转为内部辅助，避免重复说明 |
| 结果核验 | 通过版本化方案、确认、回执、对账和完成条件判断真实结果 |
| 知识治理 | 将人工修正与高质量答案转为候选，经过审核、评测后发布 |

## TraceWeave Loop

Agent 每轮持续执行：

**观察 Observe → 固证 Ground → 诊断 Diagnose → 编排 Orchestrate → 校验 Reconcile**

![TraceWeave AI Native 决策循环](docs/assets/AI%20Native%20决策循环.png)

模型负责理解非结构化输入和提出候选；规则负责资格与边界；工具负责读写业务状态；工作人员处理
高风险、冲突和例外。任何环节证据不足时，系统会继续补证、明确等待或升级人工，而不是编造结论。

## 界面预览

### 服务首页

用户可以直接描述问题，也可以继续已有服务或独立查阅产品资料。

![TraceWeave 服务首页](_shots/frontend-home-desktop.png)

### 买家服务 Agent

对话是主画布，当前排障、补证或方案确认以内嵌动作卡呈现；右侧服务上下文持续保存事实、
待补信息、承诺与并行诉求。

![TraceWeave 买家服务 Agent](_shots/frontend-service-desktop.png)

### 卖家服务工作台

工作人员在同一服务内接管，直接继承产品、消息、证据、已做步骤和未决事项。

![TraceWeave 卖家工作台](_shots/frontend-workbench-desktop.png)

[查看 UI 画板迁移与冗余审计](docs/归档/前端画板审计/前端迁移与冗余审计.md)

## 系统架构

![TraceWeave 系统架构](docs/assets/traceweave-system-architecture.png)

| 层级 | 技术与职责 |
| --- | --- |
| 体验层 | Vue 3、TypeScript、Pinia；买家服务、产品资料与卖家工作台 |
| 接入层 | FastAPI、Pydantic、REST、SSE、身份与对象权限 |
| 编排层 | LangGraph 协调主图与订单/知识/规则子图、受控委派、共享预算、持久领域状态恢复 |
| 知识层 | 官方资料、BM25、来源追踪、审核发布与回滚 |
| 规则层 | 渠道、质保、服务路径和高风险动作约束 |
| 数据层 | PostgreSQL、Alembic、附件、事件与审计记录 |
| 执行层 | Sandbox、Assisted、Live 三类业务适配器 |

## 当前能力

### 已实现

- Vue 3 买家端、服务详情、产品资料和统一卖家工作台。
- FastAPI + PostgreSQL 持久化身份、服务、消息、附件、任务、事件和知识状态。
- Cookie、CSRF、对象归属校验，以及工作人员接管和发送权控制。
- SSE 实时状态推送、断线续传和进程重启后的状态恢复。
- 公开 S1 Pro 中文说明书和 872 条赛事可见 Q&A 检索，保留来源 SHA、行号与产品 PN。
- 16 个虚拟订单、24 条明细和 329 个经销商的工作人员只读比赛沙箱。
- S1 Pro / T2080 服务上下文、产品资料和 390px/1440px 响应式页面。
- 唯一真实业务前端；静态 `/prototype` 和 Pixso 预览工程已完成迁移并移除。
- 可配置的 OpenAI 兼容模型与视觉接口；未配置时明确返回不可用。
- 有界多智能体主链、结构化产品/多诉求理解、发布 SOP 单步反馈和来源失效门控。
- 凭证核验后的订单授权、订单行/包裹、渠道与保修独立规则；补发/换货核验和退款人工登记。
- 不可变方案、一次性确认、权益去重，以及持久化赛事沙箱受理/履约/完成回执；公共进度、取消/原消息重试、人工任务领取和关闭门控。
- 普通 ASR 草稿确认、显式连续语音、分句 TTS 和“小序”七状态数字人；Qwen TTS/ASR 已完成真实闭环，故障视频支持场景变化关键帧、音轨转写、时间线观察以及 frames/direct/hybrid 配置选择。
- 可生成并检查漂移的 OpenAPI/Schema/Python/TS 合同，以及 63 条工单分组标注模板与基线 Runner。

### 尚未接入

- 真实订单、质保、维修、换货、退货和退款系统；比赛订单沙箱不具备写能力。
- 深度诊断图、持久 Checkpointer 中间结果复用、混合检索与重排、OIDC 和多租户。
- 可用的真实模型/视觉 Provider、生产 SOP 审核发布、双人细标签及冻结测试、独立审批和生产供应方履约回执。
- Capacitor iOS/Android、Tauri macOS/Windows 和按消息动态生成数字人短片；任意回复尚无 token 流式或音素级口型，语音仍缺噪声、并发、限流和容量验收；真人视频客服不在产品范围。

确认后创建本站业务单和人工队列，表示材料已登记待办理。本次交付为比赛主链首版，完整 M0–M5 和模型质量验收仍未完成；详见[实现与差距](docs/专项设计与开发指南/01-方案与实施/智能售后多智能体系统完整方案.md#201-当前实现与待开发)。

## 数据基础

产品档案来自 `service.eufy.com` 的公开内容快照：

| 数据项 | 数量 |
| --- | ---: |
| 有效产品型号 | 242 |
| 本地产品图片 | 245（覆盖 240 个产品） |
| 去重支持资源 | 5,522 |
| 下载资源 | 1,466 |
| 支持文章 | 3,706 |
| 视频 | 350 |
| 产品与资料关联 | 22,660 |
| 带正文文章 | 3,704 |

数据支持断点续跑、离线重建和 SHA-256 完整性校验。官网未公开的序列号位置、包装清单、
配件兼容关系和逐型号质保规则保持缺失，不进行推测填充。

`articles.ndjson` 中 3,704 篇非空正文通过 `make import-official-knowledge` 校验后写入
`documents/chunks`，按官网产品 ID/PN、知识类型、发布时间、来源页 SHA 和快照 SHA
追踪。官网正文为 `official` 权威层，赛事 Q&A 为 `competition` 补充层；完全重复内容
仅保留官网版本参与回答检索，旧官网来源版本保留为 `archived`。

- [数据说明](data/reference/eufy_service/full_catalog/README.md)
- [覆盖报告](data/reference/eufy_service/full_catalog/coverage_report.md)
- [SHA-256 校验清单](data/reference/eufy_service/full_catalog/SHA256SUMS)

赛事私有资料通过隔离转换器处理，不提交 Git：

| 数据项 | 运行接入 |
| --- | ---: |
| 买家可见 Q&A | 872 |
| Q&A 结构化资源引用 | 488（标准化层保留；图片 225 / 视频 118 / 页面 144 / 邮件 1） |
| 虚拟订单 / 明细 | 16 / 24 |
| 去重经销商 / 国家 | 329 / 10 |
| 历史客诉 / 隔离附件 | 63 / 10 个内嵌图片，另有 7 条远程反馈资源 URL，均不进入运行库 |

业务语义和跨表关系见[赛事原始数据完整理解](docs/专项设计与开发指南/05-知识与数据/赛事原始数据完整理解.md)；
清洗、对齐、连接、融合、质量门禁和回滚见[多源数据融合与处理实施方案](docs/专项设计与开发指南/05-知识与数据/多源数据融合与处理实施方案.md)；
完整审计、SHA、用途边界和复现方式见[赛事数据接入与系统适配](docs/专项设计与开发指南/05-知识与数据/赛事数据接入与系统适配.md)。

## 快速启动

### 运行完整应用

环境要求：

- Node.js 24+
- Python 3.12+
- PostgreSQL 16+

初始化：

```bash
make setup
createdb traceweave
make migrate
make ingest
# 资料包存在时，可选：标准化并导入只读比赛沙箱
make import-competition-data
# 校验并导入官网正文，同时重建 published 向量索引
make import-official-knowledge
```

分别启动：

```bash
make backend
```

```bash
make frontend
```

默认入口：

| 页面 | 地址 |
| --- | --- |
| 买家端 | `http://127.0.0.1:5173/` |
| 我的服务 | `http://127.0.0.1:5173/support/services` |
| 卖家工作台 | `http://127.0.0.1:5173/agent` |
| 知识与分析 | `http://127.0.0.1:5173/operations` |
| API 文档 | `http://127.0.0.1:8000/docs` |

端口被占用时以 Vite 输出为准。后端环境变量、工作人员开通、模型配置、数据备份和容器运行方式
见[后端说明](backend/README.md)。

## 验证

```bash
createdb traceweave_test
createdb traceweave_e2e
make test
make check
make test-eufy-data
```

- 后端测试覆盖持久化、权限、人工接管、SSE 恢复、附件和知识治理。
- 浏览器测试覆盖真实前后端协同、离线原型、桌面/移动布局和无障碍检查。
- `make check` 执行 Python 静态检查、迁移检查、前端类型检查和生产构建。

首次执行浏览器测试前，在 `frontend/` 运行 `npx playwright install chromium`。

## 项目结构

```text
anker/
├── frontend/                         # Vue 应用、离线原型与浏览器测试
├── backend/                          # FastAPI、PostgreSQL、SSE 与 Agent 接口
├── docs/
│   ├── 范围与总体设计/              # 产品范围、任务和系统总体设计
│   ├── 专项设计与开发指南/
│   │   ├── 01-方案与实施/           # 完整方案、实施计划和技术选型
│   │   ├── 02-产品与前端/           # 角色页面与前端交互
│   │   ├── 03-智能体/               # 编排、理解、诊断和 Prompt
│   │   ├── 04-业务与接口/           # 售后闭环、API、权限和持久化
│   │   └── 05-知识与数据/           # 多源处理、知识库、数据接入和评测
│   ├── 验证与运行/                  # 风险预案、验收场景和运行手册
│   ├── 赛事相关/                    # 赛题原文与提交材料
│   ├── contracts/                   # 机器合同清单与冻结制品
│   ├── 归档/                        # 历史材料，默认不作设计依据
│   └── assets/                       # 架构图、流程图与原型 PDF
├── data/reference/eufy_service/      # 官方公开资料快照和校验清单
├── scripts/                          # 数据抓取、校验与前端目录构建
└── Makefile                          # 统一开发、测试和数据维护入口
```

## 文档

### 推荐阅读

1. [产品介绍](docs/范围与总体设计/产品介绍.md)
2. [智能售后多智能体系统完整方案](docs/专项设计与开发指南/01-方案与实施/智能售后多智能体系统完整方案.md)
3. [系统总体设计](docs/范围与总体设计/系统总体设计.md)
4. [售后智能体升级改造实施方案](docs/专项设计与开发指南/01-方案与实施/售后智能体升级改造实施方案.md)
5. [复杂售后 Agent 核心能力与研究依据](docs/专项设计与开发指南/03-智能体/复杂售后Agent核心能力与研究依据.md)
6. [L3 业务闭环与外部系统集成](docs/专项设计与开发指南/04-业务与接口/L3业务闭环与外部系统集成设计.md)
7. [验收场景与运行手册](docs/验证与运行/验收场景与运行手册.md)

### 专项设计

- [Agent 编排层](docs/专项设计与开发指南/03-智能体/Agent编排层详细设计.md)
- [理解层](docs/专项设计与开发指南/03-智能体/理解层专项设计.md)
- [API、身份权限与持久化](docs/专项设计与开发指南/04-业务与接口/API身份权限与持久化设计.md)
- [多源数据融合与处理](docs/专项设计与开发指南/05-知识与数据/多源数据融合与处理实施方案.md)
- [知识库与数据处理](docs/专项设计与开发指南/05-知识与数据/知识库与数据处理方案.md)
- [数据接入与评测校准](docs/专项设计与开发指南/05-知识与数据/数据接入与评测校准设计.md)
- [赛事数据接入与系统适配](docs/专项设计与开发指南/05-知识与数据/赛事数据接入与系统适配.md)
- [前端原型设计](docs/专项设计与开发指南/02-产品与前端/前端原型设计.md)
- [完整文档中心](docs/README.md)

## 设计边界

- 买家只能查看本人服务，工作人员只能访问授权范围内的对象。
- 请求人工、审批通过和业务受理是三个独立状态。
- 阅读资料不等于完成排障，HTTP 成功不等于业务完成。
- 模型置信度不能替代订单、渠道、质保和权限证据。
- 外部结果未知时保持等待或进入人工核查，不重复执行高风险动作。

## Roadmap

- [x] Web 买家端、卖家工作台和离线 UI 原型
- [x] 持久服务、消息、附件、任务、人工接管和 SSE
- [x] 官方产品目录、正文检索和知识治理基础链路
- [x] 赛事知识、虚拟订单和经销商的隔离转换与只读接入
- [x] 有界多智能体、SOP 反馈、授权规则、确认登记和人工接力首版
- [x] C01-C10 工程矩阵、赛事 SOP、持久化 L3 沙箱与完成回执
- [ ] 真实模型/生产 SOP/金标验收、深度诊断、学习型重排和完整评测
- [ ] 生产订单、质保、地址、审批、供应方回调、补偿与对账
- [ ] OIDC、多租户、PWA、Capacitor、Tauri、语音与视频

---

<div align="center">

**TraceWeave：让每一次售后处理都有依据、有状态、有下一步。**

</div>
