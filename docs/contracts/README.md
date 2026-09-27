# TraceWeave 机器可校验合同清单

> 版本：v0.2
> 状态：Draft（清单已建立，合同文件尚未生成）
> 最后更新：2026-09-27
> 文档层级：合同交付清单
> 上游：[任务模块 P03](../范围与总体设计/任务模块.md#61-范围与合同)、[API 设计](../专项设计与开发指南/API身份权限与持久化设计.md)
> 下游：Pydantic 模型、TypeScript 类型、契约测试与客户端 SDK
> 导航：[文档中心](../README.md)
> 文档职责：作为机器合同制品及冻结门禁状态的唯一清单，不替代实际 OpenAPI、JSON Schema、原因码或生成类型。
>
> 本目录只记录机器合同的交付状态。当前仅有清单，不能宣称 P03 已冻结。

## 必需制品

| 路径 | 权威内容 | 当前状态 |
|---|---|---|
| `openapi.yaml` | `/api/v1` REST 路径、请求/响应、认证、错误 Schema 和幂等头 | `missing` |
| `events/*.schema.json` | SSE 信封及每种事件 payload 的 JSON Schema | `missing` |
| `reason_codes.yaml` | 原因码、所属域、稳定语义、可见角色和废弃策略 | `missing` |
| `generated/python/` | 从合同生成的 Pydantic 类型 | `missing` |
| `generated/typescript/` | 从合同生成的 TypeScript 类型 | `missing` |

## 冻结门禁

P03 仅在以下条件全部满足后从 `Draft` 改为 `Frozen`：

1. 必需制品全部存在，引用 `$ref` 可解析，OpenAPI 与 JSON Schema 校验通过。
2. 生成代码可重复生成，CI 的生成漂移检查无差异。
3. HTTP/SSE 字段均为 `snake_case`，枚举与 L1、API、Agent、前端文档一致。
4. 每种 SSE 事件都有非空强类型 payload、允许 audience、顺序语义和兼容测试。
5. 每个业务拒绝、降级、人工升级和外部错误都有注册原因码；实现不得临时返回未登记机器码。
6. 消费方契约测试覆盖当前与上一兼容 minor 版本，破坏性变更按新 major 双流迁移。

`not_run` 或仅有 Markdown 示例均不满足冻结门禁。
