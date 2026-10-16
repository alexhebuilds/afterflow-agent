# TraceWeave 机器可校验合同清单

> 版本：v0.6
> 状态：Draft（代码合同已生成，完整目标合同尚未冻结）
> 最后更新：2026-10-16
> 文档层级：合同交付清单
> 上游：[任务模块 P03](../范围与总体设计/任务模块.md#61-范围与合同)、[API 设计](../专项设计与开发指南/04-业务与接口/API身份权限与持久化设计.md)
> 下游：Pydantic 模型、TypeScript 类型、契约测试与客户端 SDK
> 导航：[文档中心](../README.md)
> 文档职责：作为机器合同制品及冻结门禁状态的唯一清单，不替代实际 OpenAPI、JSON Schema、原因码或生成类型。
>
> 本目录提供当前实现合同及冻结门禁。生成文件不表示 P03 全部通过。

## 必需制品

| 路径 | 权威内容 | 当前状态 |
|---|---|---|
| [openapi.yaml](openapi.yaml) | 当前 `/api/v1/services`、语音转写/合成、非证据生图 REST、请求响应与 Problem | 已生成；目标 `/sessions` 路径和完整响应待扩展 |
| [changed 事件](events/changed.schema.json) | SSE `changed` 信封、audience 与公共阶段/状态 payload | 已生成；仍采用快照重取，完整逐事件合同待扩展 |
| [内部合同](agent.schema.json) | 委派、结果、理解、回复、动作、业务命令和视图 | 已生成并校验 JSON Schema |
| [原因码](reason_codes.yaml) | 当前规则及运行错误码集合 | 草案；逐码业务语义和全部拒绝码待冻结 |
| [Python 类型](generated/python/models.py) | JSON Schema 生成的 Pydantic 消费类型 | 已生成，HTTP/事件消费测试通过 |
| [TypeScript 类型](generated/typescript/agent.ts) | Schema 生成类型 | 已生成；前端消费 `RunView/ActionCard`，其余 UI 类型逐步迁移 |
| [外部 Provider 合同](external-provider-contracts.md) | 订单读取、业务单提交/同步、幂等、重试和完成证据 | Adapter 与本地故障测试已实现；供应方凭据和环境待验收 |

在仓库根目录执行 `make contracts` 生成，执行 `make check` 检查生成漂移。
实现以 Pydantic/FastAPI 为源，由 `backend/scripts/export_contracts.py` 导出；
Python 使用固定 `datamodel-code-generator==0.39.0`，TS 使用脚本的 JSON Schema 转换器。
生成时不读取客户内容、模型密钥或运行记录。

当前 `/api` 保留兼容错误格式，`/api/v1` 提供 RFC 9457 Problem。角色暂保留
`visitor/buyer/seller`，目标 `guest/buyer/staff` 映射及 `/sessions` 资源迁移尚未冻结。
每种当前事件携带非空状态或描述 payload；`run_archive_ready`、分页游标、
上一 minor 版本消费测试及全部原因码语义仍须完成，因此保持 Draft。

当前 OpenAPI 已包含外部业务单显式提交/同步端点、SOP 与规则包草稿及独立审核端点；
内部 Schema 已包含强类型 `OrderLine`、`ExternalCaseResult`、`GateResult` 和版本化治理请求。
这些合同只证明本项目边界可校验，不表示真实供应方或生产环境已接通。

确认卡包含类型化的产品、订单行、脱敏地址/序列号与材料摘要。确认 challenge
只经买家授权的 `no-store` 响应返回令牌，数据库保存摘要，动作卡/SSE 不携带明文；
重复签发使旧令牌失效。写操作的 Cookie/CSRF 和适用的幂等头已在 OpenAPI 声明。

首批合同必须显式覆盖：

- `RunView/RunAttempt/ResponseState/PublicRunStage`，以及运行取消、原消息重试的请求、响应和冲突码。
- `run_status_changed`、`public_stage_changed`、`run_archive_ready` 事件；旧 attempt 事件不得覆盖当前状态。
- 消息未受理重试与已受理运行重试的不同幂等作用域。
- 取消不删除消息、不回滚已提交业务；迟到模型/工具结果只留审计。
- 运行归档 manifest、脱敏级别、`verified_recorded_replay` 标记、Node/Tool/Rule/Gate
  记录、审计链头和内容 SHA-256。

## 冻结门禁

P03 仅在以下条件全部满足后从 `Draft` 改为 `Frozen`：

1. 必需制品全部存在，引用 `$ref` 可解析，OpenAPI 与 JSON Schema 校验通过。
2. 生成代码可重复生成，CI 的生成漂移检查无差异。
3. HTTP/SSE 字段均为 `snake_case`，枚举与 L1、API、Agent、前端文档一致。
4. 每种 SSE 事件都有非空强类型 payload、允许 audience、顺序语义和兼容测试。
5. 每个业务拒绝、降级、人工升级和外部错误都有注册原因码；实现不得临时返回未登记机器码。
6. 消费方契约测试覆盖当前与上一兼容 minor 版本，破坏性变更按新 major 双流迁移。
7. 取消、重试、人工抢占、SSE 断线和迟到事件的状态模型通过生成类型的端到端契约测试。

`not_run` 或仅有 Markdown 示例均不满足冻结门禁。
