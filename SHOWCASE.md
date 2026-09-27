<div align="center">

# 迹序 TraceWeave

**把模糊求助编织成可执行、可接续、可核验的售后服务轨迹**

面向智能硬件复杂售后的 AI Native Support 系统。<br>
连接多模态理解、主动诊断、多诉求编排、可信知识、人工协同与业务结果核验。

![Vue 3.5](https://img.shields.io/badge/Vue-3.5-42b883?logo=vuedotjs&logoColor=white)
![TypeScript 6](https://img.shields.io/badge/TypeScript-6-3178c6?logo=typescript&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16+-4169e1?logo=postgresql&logoColor=white)
![Playwright](https://img.shields.io/badge/Browser_Tests-10-2eAD33?logo=playwright&logoColor=white)
![Status](https://img.shields.io/badge/Status-Validated_Prototype-005f92)

[原型图册 PDF](./docs/assets/TraceWeave-Prototype-Gallery.pdf)
· [系统总体设计](./docs/范围与总体设计/系统总体设计.md)
· [完整文档中心](./docs/README.md)
· [快速启动](#快速启动)

</div>

---

## 为什么是 TraceWeave

复杂售后真正困难的部分不是生成一句回复，而是把用户的图片、描述、产品型号、订单渠道、
质保规则、排障反馈和多个诉求持续组织起来，并在 AI、人工和业务系统之间可靠流转。

TraceWeave 将每次求助建模为一条持久服务轨迹：

- **看得懂：**从文本、图片和附件中提取产品、部件、错误码与候选事实。
- **问得准：**围绕当前最大信息缺口追问，避免固定问卷和重复沟通。
- **分得清：**将排障、质保、维修、退换等诉求拆成独立任务，不互相覆盖。
- **接得住：**人工接管时继承事实、证据、已做步骤、承诺和未决事项。
- **办得稳：**模型负责理解与编排，规则负责资格，工具负责执行，回执负责证明结果。

> [!IMPORTANT]
> 本项目是竞赛验证原型，不是 eufy 官方产品。产品与公开资料来自官方支持站快照；
> 订单、个人质保结论和外部售后办理不会被伪造成真实结果。

## 核心能力

| 能力 | 解决的问题 | 关键设计 |
| --- | --- | --- |
| 多模态理解 | 用户只提供模糊图片或一句话 | VLM 候选事实、图文证据位置、质量与冲突检查 |
| 主动诊断 | 固定问卷问题多、信息增益低 | 诊断假设、最小必要追问、单步排障与反馈 |
| 多诉求编排 | 排障、质保和维修混在一起 | 持久任务、依赖关系、独立状态和未决事项 |
| 可信知识 | FAQ 能回答但缺少依据 | 官方资料、来源引用、混合检索和无答案策略 |
| 人机共享控制 | 转人工后需要重新解释 | 结构化交接包、发送权控制和同一服务接续 |
| 结果核验 | 建单成功被误报为业务完成 | 方案版本、确认、回执、对账和完成谓词 |

## TraceWeave Loop

AI 每轮不只生成回复，而是持续执行：

**观察 Observe → 固证 Ground → 诊断 Diagnose → 编排 Orchestrate → 校验 Reconcile**

![TraceWeave AI Native 决策循环](./docs/assets/AI%20Native%20决策循环.png)

这套循环把模型的模糊理解能力限制在可审计边界内：可见观察不等于故障确诊，故障判断不等于
售后资格，接口调用成功也不等于业务完成。

## 产品体验

### 买家服务 Agent

对话是主画布，当前排障、补证或方案确认以内嵌动作卡呈现。桌面右侧持续显示服务事实、
待补信息、承诺与并行诉求，移动端按需展开。

![买家服务 Agent](./_shots/prototype-service-desktop.png)

### 卖家服务工作台

工作人员在同一服务中接管，直接继承完整上下文。三栏工作区同时承载队列、沟通和结构化处理，
避免在多个系统间复制信息。

![卖家服务工作台](./_shots/prototype-workbench-desktop.png)

### 移动端

![移动端服务 Agent](./_shots/prototype-service-mobile.png)

<details>
<summary><strong>查看完整 UI 图册</strong></summary>

图册共 23 页，包含当前产品原型、买家与卖家关键状态、运营端以及早期视觉探索。

[下载 TraceWeave UI 原型图册 PDF](./docs/assets/TraceWeave-Prototype-Gallery.pdf)

</details>

## 端到端流程

![TraceWeave 端到端服务流程](./docs/assets/端到端服务流程.png)

1. 用户提交文本、图片、附件或操作反馈。
2. 系统识别产品、意图、情绪、风险和信息缺口。
3. 证据进入账本，多项诉求分别生成持久任务。
4. Agent 在追问、检索、排障、业务协同和人工升级之间选择下一步。
5. 高风险资格由规则判断，副作用操作需要授权、确认与幂等保护。
6. 外部结果经过回执和对账核验，全部诉求闭合后才结束服务。

## 系统架构

![TraceWeave 系统架构](./docs/assets/traceweave-system-architecture.png)

| 层级 | 技术与职责 |
| --- | --- |
| 体验层 | Vue 3、TypeScript、Pinia、响应式买家端与卖家工作台 |
| 接入层 | FastAPI、Pydantic、REST、SSE、身份与对象权限 |
| 编排层 | 有界 Agent 状态机、人工中断、动作预算和恢复 |
| 知识层 | 官方资料、BM25、来源追踪、审核发布与回滚 |
| 规则层 | 渠道、质保、服务路径和高风险动作约束 |
| 数据层 | PostgreSQL、Alembic、附件、事件和审计记录 |
| 执行层 | 沙箱、人工代办与正式业务适配器的统一合同 |

## 数据基础

公开产品档案来自 `service.eufy.com` 的可追溯快照：

| 数据项 | 数量 |
| --- | ---: |
| 有效产品型号 | 241 |
| 去重支持资源 | 5,456 |
| 下载资源 | 1,458 |
| 支持文章 | 3,640 |
| 视频 | 358 |
| 产品与资料关联 | 22,569 |
| 带正文文章 | 3,639 |

- [快照说明](./data/reference/eufy_service/full_catalog/README.md)
- [覆盖报告](./data/reference/eufy_service/full_catalog/coverage_report.md)
- [SHA-256 校验清单](./data/reference/eufy_service/full_catalog/SHA256SUMS)

## 快速启动

### 仅查看 UI 原型

原型不依赖后端：

```bash
npm --prefix frontend install
npm --prefix frontend run dev
```

打开 `http://127.0.0.1:5173/prototype`。

### 启动完整工程

要求 Node.js 24+、Python 3.12+ 和 PostgreSQL 16+。

```bash
make setup
createdb traceweave
make migrate
make ingest
```

分别启动后端和前端：

```bash
make backend
make frontend
```

默认入口：

| 入口 | 地址 |
| --- | --- |
| 买家端 | `http://127.0.0.1:5173/` |
| 无后端 UI 原型 | `http://127.0.0.1:5173/prototype` |
| 卖家工作台 | `http://127.0.0.1:5173/agent` |
| 知识与分析 | `http://127.0.0.1:5173/operations` |
| API 文档 | `http://127.0.0.1:8000/docs` |

完整环境变量、工作人员开通和容器说明见[后端运行文档](./backend/README.md)。

## 验证

```bash
make check
make test
make test-eufy-data
```

- 16 项后端自动化测试覆盖持久化、权限、人工接管、SSE 恢复与知识治理。
- 10 项浏览器测试覆盖真实前后端协同、离线原型、桌面/移动响应式和无障碍检查。
- 官方快照支持断点续跑、离线重建和 SHA-256 完整性校验。

## 项目结构

```text
anker/
├── frontend/                         # Vue 买家端、卖家工作台与离线 UI 原型
├── backend/                          # FastAPI、PostgreSQL、SSE 与 Agent 接口
├── docs/
│   ├── 范围与总体设计/              # 产品范围、任务与系统总体设计
│   ├── 专项设计与开发指南/          # Agent、L3、API、知识、评测与前端详设
│   ├── 验证与运行/                  # 风险预案、验收场景和运行手册
│   └── assets/                       # 架构图、流程图与原型 PDF
├── data/reference/eufy_service/      # 官方公开资料快照与校验清单
├── scripts/                          # 抓取、校验和前端目录构建工具
└── Makefile                          # 统一开发、测试和数据维护入口
```

## 文档导航

### 先看这五份

1. [产品介绍](./docs/范围与总体设计/产品介绍.md)
2. [系统总体设计](./docs/范围与总体设计/系统总体设计.md)
3. [复杂售后 Agent 核心能力与研究依据](./docs/专项设计与开发指南/复杂售后Agent核心能力与研究依据.md)
4. [L3 业务闭环与外部系统集成](./docs/专项设计与开发指南/L3业务闭环与外部系统集成设计.md)
5. [验收场景与运行手册](./docs/验证与运行/验收场景与运行手册.md)

### 按主题深入

- [Agent 编排层详细设计](./docs/专项设计与开发指南/Agent编排层详细设计.md)
- [理解层专项设计](./docs/专项设计与开发指南/理解层专项设计.md)
- [API、身份、权限与持久化](./docs/专项设计与开发指南/API身份权限与持久化设计.md)
- [知识库与数据处理](./docs/专项设计与开发指南/知识库与数据处理方案.md)
- [数据接入与评测校准](./docs/专项设计与开发指南/数据接入与评测校准设计.md)
- [前端原型设计](./docs/专项设计与开发指南/前端原型设计.md)
- [全部文档及权威边界](./docs/README.md)

## 当前边界与路线图

**已验证：**Web 买家与卖家流程、服务持久化、身份权限、人工接管、附件、知识检索、SSE
状态恢复、真实公开产品目录和响应式 UI。

**继续建设：**LangGraph SOP、混合检索与重排、完整 L3 业务沙箱、OIDC、多租户、
Capacitor/Tauri、ASR/TTS、视频证据和正式效果评测。

**接入条件：**订单、经销商、质保、维修、退换货和退款必须取得正式业务接口与授权后才能
标记为真实能力；此前仅保留清晰标注的演示状态。

---

<div align="center">

**TraceWeave：让每一次售后处理都有依据、有状态、有下一步。**

</div>
