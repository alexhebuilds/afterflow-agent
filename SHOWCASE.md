# TraceWeave 评委快速导览

> 迹序 TraceWeave 是面向智能硬件复杂售后的 AI Native 服务方案。它不是把 FAQ
> 放进聊天框，而是将多模态理解、主动诊断、多诉求编排、人工接续和业务结果核验组织成
> 一条连续、可追溯的服务轨迹。

## 一分钟了解

| 项目 | 内容 |
| --- | --- |
| 参赛方向 | 智能服务 |
| 当前验证对象 | eufy S1 Pro / T2080 / RoboVac |
| 核心用户 | 访客、买家、卖家（工作人员） |
| 核心机制 | TraceWeave Loop：观察、固证、诊断、编排、校验 |
| 产品资料 | 241 个公开产品、5,456 项去重支持资源 |
| 当前边界 | 产品与公开资料来自官方快照；订单、个人质保结论和外部售后办理不伪造 |

## 原型图册

[查看或下载 TraceWeave UI 原型图册（PDF，共 23 页）](./docs/assets/TraceWeave-Prototype-Gallery.pdf)

图册收录 `_shots` 目录中的全部图片：前 5 页为当前产品原型，后续页面为买家、卖家、
运营端的补充状态及早期视觉探索，便于完整查看方案演进。

## 核心体验

### 买家服务 Agent

对话是主画布，当前排障、补证或方案确认以内嵌动作卡呈现；服务上下文持续保存事实、
待补信息、承诺和并行诉求。

![买家服务 Agent：对话、当前动作与服务上下文](./_shots/prototype-service-desktop.png)

### 人工连续接管

工作人员在同一服务内接管，直接继承产品、消息、证据、已做步骤和未决事项，无需让买家
重新说明。AI 在人工接管后转为内部辅助，不与工作人员同时向买家发言。

![卖家服务工作台：队列、沟通与结构化处理摘要](./_shots/prototype-workbench-desktop.png)

### 移动端服务

移动端保持对话、当前动作和输入区的主次关系，服务上下文按需展开。

![移动端服务 Agent](./_shots/prototype-service-mobile.png)

## 核心方案图

### AI Native 决策循环

![TraceWeave Loop：观察、固证、诊断、编排与校验](./docs/assets/AI%20Native%20决策循环.png)

### 端到端服务流程

![从首次求助到排障、人工协同与结果核验](./docs/assets/端到端服务流程.png)

### 系统架构

![TraceWeave 系统架构](./docs/assets/traceweave-system-architecture.png)

## 推荐阅读

1. [预赛方案全文](./docs/assets/提交模版.md)：问题定义、完整方案、业务价值和创新点。
2. [产品介绍](./docs/范围与总体设计/产品介绍.md)：产品定位、目标用户和完整体验。
3. [系统总体设计](./docs/范围与总体设计/系统总体设计.md)：系统边界、总体架构和端到端链路。
4. [复杂售后 Agent 核心能力](./docs/专项设计与开发指南/复杂售后Agent核心能力与研究依据.md)：证据、诊断、主动追问和任务图。
5. [Agent 编排层详细设计](./docs/专项设计与开发指南/Agent编排层详细设计.md)：State、节点、规则、工具和恢复机制。
6. [L3 业务闭环与外部系统集成](./docs/专项设计与开发指南/L3业务闭环与外部系统集成设计.md)：方案、审批、回执、对账和补偿。
7. [前端原型设计](./docs/专项设计与开发指南/前端原型设计.md)：路由、状态、Agent 对话和多端交互。
8. [数据接入与评测校准](./docs/专项设计与开发指南/数据接入与评测校准设计.md)：数据划分、指标和效果验证。
9. [验收场景与运行手册](./docs/验证与运行/验收场景与运行手册.md)：可复现的验收流程。
10. [完整文档中心](./docs/README.md)：全部文档及其权威边界。

## 数据与复现

- [eufy 官方公开资料快照说明](./data/reference/eufy_service/full_catalog/README.md)
- [数据覆盖报告](./data/reference/eufy_service/full_catalog/coverage_report.md)
- [工程启动与测试说明](./README.md)
- [后端运行说明](./backend/README.md)

无需后端即可查看完整 UI 原型：

```bash
npm --prefix frontend install
npm --prefix frontend run dev
```

浏览器访问 `http://127.0.0.1:5173/prototype`。原型中的产品目录和公开资料使用真实快照；
订单、个人质保结论及服务办理使用隔离示例，不代表已接入真实业务系统。
