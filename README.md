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

![TraceWeave 服务首页](_shots/prototype-home-desktop.png)

### 买家服务 Agent

对话是主画布，当前排障、补证或方案确认以内嵌动作卡呈现；右侧服务上下文持续保存事实、
待补信息、承诺与并行诉求。

![TraceWeave 买家服务 Agent](_shots/prototype-service-desktop.png)

### 卖家服务工作台

工作人员在同一服务内接管，直接继承产品、消息、证据、已做步骤和未决事项。

![TraceWeave 卖家工作台](_shots/prototype-workbench-desktop.png)

[查看全部 23 页 UI 原型图册](docs/assets/TraceWeave-Prototype-Gallery.pdf)

## 系统架构

![TraceWeave 系统架构](docs/assets/traceweave-system-architecture.png)

| 层级 | 技术与职责 |
| --- | --- |
| 体验层 | Vue 3、TypeScript、Pinia；买家服务、产品资料与卖家工作台 |
| 接入层 | FastAPI、Pydantic、REST、SSE、身份与对象权限 |
| 编排层 | 有界 Agent 状态、人工中断、动作预算和中断恢复 |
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
- 官方 S1 Pro 中文说明书正文检索，以及来源页码和 SHA 校验。
- 无需后端的 `/prototype` 完整 UI 原型和真实公开产品目录。
- 可配置的 OpenAI 兼容模型与视觉接口；未配置时明确返回不可用。

### 尚未接入

- 真实订单、经销商、质保、维修、换货、退货和退款系统。
- 完整 LangGraph SOP、混合检索与重排、OIDC 和多租户。
- Capacitor iOS/Android、Tauri macOS/Windows、ASR/TTS 和实时视频。

方案确认在当前阶段只保存站内待办，系统不会生成虚假的外部工单、回执或完成状态。

## 数据基础

产品档案来自 `service.eufy.com` 的公开内容快照：

| 数据项 | 数量 |
| --- | ---: |
| 有效产品型号 | 241 |
| 去重支持资源 | 5,456 |
| 下载资源 | 1,458 |
| 支持文章 | 3,640 |
| 视频 | 358 |
| 产品与资料关联 | 22,569 |
| 带正文文章 | 3,639 |

数据支持断点续跑、离线重建和 SHA-256 完整性校验。官网未公开的序列号位置、包装清单、
配件兼容关系和逐型号质保规则保持缺失，不进行推测填充。

- [数据说明](data/reference/eufy_service/full_catalog/README.md)
- [覆盖报告](data/reference/eufy_service/full_catalog/coverage_report.md)
- [SHA-256 校验清单](data/reference/eufy_service/full_catalog/SHA256SUMS)

## 快速启动

### 仅运行 UI 原型

原型不依赖后端或数据库：

```bash
npm --prefix frontend install
npm --prefix frontend run dev
```

访问 `http://127.0.0.1:5173/prototype`。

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
| UI 原型 | `http://127.0.0.1:5173/prototype` |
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
│   ├── 专项设计与开发指南/          # Agent、L3、API、知识、评测和前端详设
│   ├── 验证与运行/                  # 风险预案、验收场景和运行手册
│   └── assets/                       # 架构图、流程图与原型 PDF
├── data/reference/eufy_service/      # 官方公开资料快照和校验清单
├── scripts/                          # 数据抓取、校验与前端目录构建
└── Makefile                          # 统一开发、测试和数据维护入口
```

## 文档

### 推荐阅读

1. [产品介绍](docs/范围与总体设计/产品介绍.md)
2. [系统总体设计](docs/范围与总体设计/系统总体设计.md)
3. [复杂售后 Agent 核心能力与研究依据](docs/专项设计与开发指南/复杂售后Agent核心能力与研究依据.md)
4. [L3 业务闭环与外部系统集成](docs/专项设计与开发指南/L3业务闭环与外部系统集成设计.md)
5. [验收场景与运行手册](docs/验证与运行/验收场景与运行手册.md)

### 专项设计

- [Agent 编排层](docs/专项设计与开发指南/Agent编排层详细设计.md)
- [理解层](docs/专项设计与开发指南/理解层专项设计.md)
- [API、身份权限与持久化](docs/专项设计与开发指南/API身份权限与持久化设计.md)
- [知识库与数据处理](docs/专项设计与开发指南/知识库与数据处理方案.md)
- [数据接入与评测校准](docs/专项设计与开发指南/数据接入与评测校准设计.md)
- [前端原型设计](docs/专项设计与开发指南/前端原型设计.md)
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
- [ ] LangGraph SOP、混合检索、重排和完整评测
- [ ] 持久化 L3 业务沙箱与订单、质保、地址、审批、回执、对账
- [ ] OIDC、多租户、PWA、Capacitor、Tauri、语音与视频

---

<div align="center">

**TraceWeave：让每一次售后处理都有依据、有状态、有下一步。**

</div>
