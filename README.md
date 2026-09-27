# 迹序 TraceWeave

面向智能硬件复杂售后的可信 AI Support 产品，覆盖多模态故障理解、产品消歧、知识检索、规则约束、人工协作与业务闭环。

> 评审入口：[TraceWeave 评委快速导览](SHOWCASE.md) · [UI 原型图册 PDF](docs/assets/TraceWeave-Prototype-Gallery.pdf)

目标前端以 `/` 开始或继续服务，`/support/services` 展示“我的服务”，详情先看问题、进度和下一步，再查看沟通记录。`/support/*` 保留搜索、产品资料、订单/质保和联系支持。身份仅有访客、买家、卖家（工作人员）；卖家工作台的 `/agent` 服务处理与 `/operations` 知识分析共用身份和导航，审批等功能不另设岗位角色。`/ai-support` 与 `/buyer` 仅跳转到 `/`。详细边界以 [`docs/README.md`](docs/README.md) 为准。

## 当前实现

- `frontend/src/live/`：Vue 3 + TypeScript；服务首页、我的服务、详情与统一卖家工作台，全部调用真实 API。
- `frontend/src/prototype/`：`/prototype` 下无需后端的完整产品 UI 原型；产品与公开资料读取 eufy 官方快照，订单、个人质保和服务办理仍为隔离的示例状态。
- `backend/`：FastAPI + PostgreSQL + Alembic；身份、消息、附件、任务、人工接管、事件和知识治理持久保存。
- 官方 S1 Pro 资料目录与中文说明书正文入库；BM25 词法检索返回原文、页码和 SHA。
- 可配置兼容 OpenAI 的模型与视觉接口；未配置时明确不可用，不生成预设 AI 回答。

已移除运行时 fixture、岗位切换器及旧 Mock API。注册只创建买家，工作人员通过管理命令开通；所有服务与附件均由后端校验归属，工作人员回复需要有效接管。新问题不会覆盖旧服务。

订单/质保、外部维修退换、语音和视频未接入。方案确认只保存本站待办，外部业务不得标记完成。当前为可运行的真实 Web 原型，尚未覆盖总体设计的 LangGraph SOP、完整 L3、OIDC、多租户、五平台与正式效果评测。

## 本地启动

环境要求：Node.js 24+、Python 3.12+、运行中的 PostgreSQL 16+。默认使用当前系统用户通过本机 Unix Socket 连接，可在 `backend/.env` 设置 `DATABASE_URL`。

```bash
make setup
createdb traceweave
make migrate
make ingest
```

分别在两个终端启动：

```bash
make backend
```

```bash
make frontend
```

入口：

- 买家端：`http://127.0.0.1:5173/`
- 完整 UI 原型：`http://127.0.0.1:5173/prototype`
- 我的服务：`http://127.0.0.1:5173/support/services`
- 自助服务：`http://127.0.0.1:5173/support/search`
- 卖家工作台：`http://127.0.0.1:5173/agent`、`/operations`

端口被占用时以 Vite 输出为准。指定后端代理：`API_PROXY_TARGET=http://127.0.0.1:8001 npm --prefix frontend run dev -- --port 5175`。API 文档：`http://127.0.0.1:8000/docs`。工作人员开通、模型配置和数据备份见[后端说明](backend/README.md)。

执行检查：

```bash
createdb traceweave_test
createdb traceweave_e2e
make test
make check
```

首次浏览器测试前，在 `frontend/` 执行 `npx playwright install chromium`。测试使用独立数据库；`make test` 包含后端与浏览器验证，`make test-ui` 仅跑浏览器。

容器启动见[后端说明](backend/README.md#容器运行)。Compose 已配置 PostgreSQL、迁移、附件卷和 SSE 代理；本次环境没有运行 Docker daemon，仅验证配置，未完成容器构建验收。

## 文档

- `docs/README.md`：文档总入口、阅读路径与权威来源
- [产品介绍](docs/范围与总体设计/产品介绍.md)：产品定位、目标用户、核心能力、使用流程与当前进展
- `docs/范围与总体设计/系统总体设计.md`：系统边界、总体架构、关键链路和实现状态
- `安克智能服务赛道.md`：赛题背景与目标
- `docs/范围与总体设计/任务模块.md`：系统任务模块拆分
- `docs/专项设计与开发指南/技术方案设计.md`：技术选型与方案论证
- `docs/专项设计与开发指南/产品视角-角色与页面体系.md`：角色、页面体系与信息边界
- [产品整合与 UI 原型方案](docs/专项设计与开发指南/产品整合与UI原型方案.md)：产品档案与服务轨迹整合、完整页面和数据替换边界
- `docs/专项设计与开发指南/理解层专项设计.md`：意图、候选证据、多模态与服务信号
- `docs/专项设计与开发指南/Agent编排层详细设计.md`：Agent 编排设计
- [复杂售后核心能力与研究依据](docs/专项设计与开发指南/复杂售后Agent核心能力与研究依据.md)：证据、诊断、主动追问、任务图与文献
- [L3 业务闭环与外部系统集成](docs/专项设计与开发指南/L3业务闭环与外部系统集成设计.md)：真实办理、沙箱、回执、对账和补偿
- [API 身份权限与持久化](docs/专项设计与开发指南/API身份权限与持久化设计.md)：接口、认证、权限、ERD、事务与迁移
- [数据接入与评测校准](docs/专项设计与开发指南/数据接入与评测校准设计.md)：数据待发放时的合同、划分、校准与效果验证
- `docs/专项设计与开发指南/知识库与数据处理方案.md`：知识库及数据处理
- `docs/专项设计与开发指南/前端原型设计.md`：前端交互原型
- `docs/专项设计与开发指南/模型训练决策与微调方案.md`：模型训练与微调
- `docs/专项设计与开发指南/Prompt调优指南.md`：Prompt 调优方案
- `docs/验证与运行/风险预案与降级方案.md`：风险控制与降级
- `docs/验证与运行/验收场景与运行手册.md`：验收场景、固定夹具与运行检查
- `data/reference/eufy_service/full_catalog/`：Eufy 官方支持站 241 个有效产品、
  5,456 个去重资源及 3,640 个关联文章页面的可追溯公开参考快照
- `frontend/public/catalog/`：由 `scripts/build_eufy_frontend_catalog.py` 生成的浏览器目录、
  资料索引和正文分片；运行 `make build-eufy-frontend-catalog` 可重复构建
- `data/reference/teammate_submission/`：同事方案配套原始数据，仅作隔离参考
