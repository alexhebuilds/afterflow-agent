# TraceWeave 外部 Provider 合同

> 版本：v1.1
> 状态：Implemented（本地契约与故障测试通过；供应方环境待验收）
> 最后更新：2026-10-16
> 上游：[L3 业务闭环与外部系统集成设计](../专项设计与开发指南/04-业务与接口/L3业务闭环与外部系统集成设计.md)
> 关联：[OpenAPI](openapi.yaml)、[内部合同](agent.schema.json)、[后端运行说明](../../backend/README.md)
>
> 本文只定义 TraceWeave 当前 Adapter 要求，不表示任何生产供应方已经提供或通过这些接口。

## 1. 运行模式

| 配置 | 值 | 行为 |
|---|---|---|
| `ORDER_INTEGRATION_MODE` | `sandbox` | 读取已导入的赛事虚拟订单 |
| `ORDER_INTEGRATION_MODE` | `external` | 调用本文的外部订单接口 |
| `ORDER_INTEGRATION_MODE` | `disabled` | 返回明确不可用，不回退到沙箱 |
| `CASE_INTEGRATION_MODE` | `sandbox`（默认） | 适用补发/换货走同后端赛事沙箱，持久化受理与受控履约；不调用生产系统 |
| `CASE_INTEGRATION_MODE` | `assisted` | 持久化人工登记；退款政策缺失也只能登记待审核诉求 |
| `CASE_API_BASE_URL` 为空 | - | 不调用外部供应方；业务行为由上述实际模式决定，不能一概写成 assisted |
| `CASE_API_BASE_URL` 非空 | - | 获授权工作人员可显式提交和同步外部业务单；未验收不得宣称生产可用 |

模式由服务端配置。客户端、模型和 Prompt 均不能选择环境或覆盖 Base URL。

## 2. 通用要求

- 认证：`Authorization: Bearer <server-side-token>`。
- 关联：`X-Request-ID` 必须被供应方日志保留并可查询。
- JSON：请求和响应使用 `application/json`、UTF-8，未知字段由当前严格 Schema 拒绝。
- 时间：使用带时区的 RFC 3339；`verified_at` 不得使用无时区时间。
- 敏感数据：日志只保存参数摘要或 SHA-256，不保存 Token、完整订单号、完整地址或附件正文。
- 超时与重试由 `TOOL_TIMEOUT`、`TOOL_MAX_ATTEMPTS`、`TOOL_RETRY_BASE_SECONDS` 控制。
- 仅网络错误、HTTP 429 和 5xx 自动重试；其他 4xx、Schema 错误和业务拒绝不自动重试。
- 失败窗口达到 `TOOL_CIRCUIT_FAILURE_THRESHOLD` 后熔断；窗口由
  `TOOL_CIRCUIT_WINDOW_SECONDS` 控制。

## 3. 订单读取

### 3.1 请求

```http
GET {ORDER_API_BASE_URL}/orders/{url_encoded_order_ref}
Authorization: Bearer <ORDER_API_TOKEN>
X-Request-ID: <delegation_id>
```

调用前必须存在与当前服务、订单、所有者和用途绑定的有效订单授权。授权校验失败时不会请求供应方。

### 3.2 成功响应

```json
{
  "status": "found",
  "lines": [
    {
      "line_id": "line-001",
      "sku": "T2080",
      "product": "eufy S1 Pro",
      "purchase_date": "2026-01-01",
      "warranty_end_date": "2027-01-01",
      "package_id": "package-001",
      "tracking_status": "in transit",
      "delivery_status": "not_delivered",
      "dataset_sha256": "64-character-lowercase-or-uppercase-hex-source-hash",
      "source_row": 1
    }
  ]
}
```

`status` 允许 `found/not_found/error/verification_required`。Adapter 会补充本地
`grant_id` 和 `observed_at`，供应方不得依赖客户端传入这两个字段。
`delivery_status` 只允许 `delivered/not_delivered/unknown`，不得从自由文本猜测。

### 3.3 HTTP 语义

| 响应 | 处理 |
|---|---|
| `200` | 严格校验响应；校验失败为 `ORDER_SCHEMA_INVALID` |
| `404` | 规范化为 `not_found`，不是系统错误 |
| `429`、`5xx` | 可重试，耗尽后失败并转安全降级 |
| 其他 `4xx` | 不可重试 Provider 错误 |
| 网络错误/超时 | 可重试；截止时间到达后不再发起请求 |

## 4. 外部业务单

### 4.1 提交

```http
POST {CASE_API_BASE_URL}/cases
Authorization: Bearer <CASE_API_TOKEN>
Idempotency-Key: <stable-tool-idempotency-key>
X-Request-ID: <tool_run_id>
Content-Type: application/json
```

```json
{
  "case_ref": "LOCAL-CASE-...",
  "action_type": "replacement",
  "product": "T2080",
  "order_ref": "Anker001",
  "line_id": "line-001",
  "address_ref": "address-resource-reference",
  "address_version": 1,
  "sn_suffix": "***1234",
  "evidence_refs": ["evidence-id"]
}
```

完整地址、完整 SN、附件二进制和模型上下文不得发送。`address_ref` 必须指向供应方已约定的受控地址资源；当前赛事 assisted 数据不等同真实地址集成。

提交响应：

```json
{
  "external_case_ref": "provider-case-001",
  "status": "accepted",
  "provider_event_id": "event-001",
  "verified_at": "2026-10-13T10:00:00Z"
}
```

提交只允许 `accepted/in_progress/rejected`。若首次提交直接返回 `completed`，
Adapter 以 `CASE_PREMATURE_COMPLETION` 拒绝，防止把“建单成功”冒充“履约完成”。

### 4.2 状态同步

```http
GET {CASE_API_BASE_URL}/cases/{url_encoded_external_case_ref}
Authorization: Bearer <CASE_API_TOKEN>
Idempotency-Key: <stable-sync-idempotency-key>
X-Request-ID: <tool_run_id>
```

响应沿用 `ExternalCaseResult`：

```json
{
  "external_case_ref": "provider-case-001",
  "status": "completed",
  "provider_event_id": "event-009",
  "verified_at": "2026-10-13T10:30:00Z"
}
```

只有 `status=completed` 且同时存在非空 `provider_event_id` 与 `verified_at` 时，
本地任务才可进入 `completed`。HTTP 200、本地 `ToolRun` 成功或外部单号存在均不构成履约完成。

### 4.3 幂等与状态

- `Idempotency-Key` 对同一权益、工具和规则/业务单版本保持稳定。
- 供应方必须在约定窗口内对相同键返回同一业务结果，不得创建重复业务单。
- TraceWeave 使用 PostgreSQL advisory transaction lock 串行化同键并发请求。
- 已完成的 `ToolRun` 会直接复用强类型结果；失败记录可在策略允许时重新执行。
- 当前实现使用显式同步接口，不含供应方回调 Inbox、验签、取消或补偿；需要这些能力的供应方在生产接入前必须扩展合同并完成故障演练。

## 5. 验收门禁

从 `sandbox/assisted` 切换到真实外部模式前，供应方环境必须证明：

1. Token scope、网络白名单、密钥轮换和紧急禁用有效。
2. 订单 404、429、5xx、超时、无效 Schema 和授权撤回均按合同处理。
3. 业务单重复提交不重复建单，状态延迟不会被误报为完成。
4. `provider_event_id` 可在供应方审计中反查，`verified_at` 来源可信。
5. 限流、熔断、重启、数据库瞬断和供应方不可用时无重复副作用。
6. 每个业务类型的完成谓词由业务方书面确认，不能共用一个泛化 `completed`。

未完成上述验收时，健康接口必须继续报告 `orders_mode=sandbox/unavailable` 和
`cases_mode=sandbox/assisted` 中的实际降级模式，页面也必须保持相同口径；不得报告 `live`。
