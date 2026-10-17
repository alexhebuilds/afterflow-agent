# API、身份权限与持久化设计

> 版本：v2.5
> 状态：Active（完整目标合同；已落地的原型范围见下方实现说明）
> 最后更新：2026-10-17
> 文档层级：L2 服务端详细设计
> 上游：[系统总体设计](../../范围与总体设计/系统总体设计.md)
> 下游：FastAPI Router、Pydantic/OpenAPI、SQLAlchemy/Alembic、授权依赖、事件与 Worker
> 关联：[L3 设计](./L3业务闭环与外部系统集成设计.md)、[Agent 设计](../03-智能体/Agent编排层详细设计.md)、[前端设计](../02-产品与前端/前端原型设计.md)
> 导航：[文档中心](../../README.md)
>
> 文档职责：定义目标 REST 合同、身份与对象授权、关系模型、约束、迁移和事务边界。本文端点均为本系统设计，不是已确认的安克生产接口。

### 当前实现说明（实现证据截至 2026-10-17）

旧内存 API 已删除，实际 Router 为 `backend/app/api/live.py`。当前标准入口 `/api/v1` 提供三类身份 `visitor/buyer/seller`、Cookie/CSRF、买家自助注册、管理命令开通工作人员、明确访客绑定、服务/附件对象授权、PostgreSQL/Alembic、幂等与行锁、人工租约、持续 SSE 及持久模型任务；旧 `/api` 同等鉴权兼容。`/docs` 与生成合同为当前接口事实来源。

`GET /api/v1/services` 的当前摘要投影包含 `latest_reply`，仅取每项服务最近一条买家可见的 `ai/human/system` 已发送回复；没有公开回复时为 `null`。查询使用分区排序一次性取回各服务最新回复，首页不得为三条摘要追加逐项详情请求。该字段只用于列表预览，不替代 `next_action`、消息分页或服务状态。

`POST /api/v1/services` 使用受控 `product_id`，拒绝自由 `product` 和未定义字段；有首轮附件时传 `defer_analysis=true`，上传后由 `/services/{ref}/start-analysis` 启动原消息。后续消息使用 `attachment_refs`；缺引用且 `use_images=true` 的请求仍有最新两项视觉材料兼容回退，不能承诺任何请求均禁止跨消息取图。

纯文字首次求助使用 `defer_analysis=false`，由 `POST /services` 建档并直接启动分析；有图片时才使用 `defer_analysis=true`，创建持久记录并跳转详情页，再通过 `POST /services/{ref}/attachments` 保存图片，最后调用 `start-analysis`。异常中断且尚无运行的记录可在详情页显式重发 `start-analysis`。图片和产品理解均发生在跳转后的首轮任务中。`POST /products/identify` 及 30 分钟主体绑定暂存令牌继续作为显式产品识别合同，`POST /services/{ref}/attachments/staged` 可将其一次性转为服务附件，但不再是首页首次求助的前置步骤。任何附件失败都不得继续调用 `start-analysis`。

这是单组织实现：所有工作人员可查看队列/维护知识，回复和订单授权要求有效接管；未实现 OIDC、多租户/店铺/队列授权与独立审批。版本使用请求体 `expected_version`，冲突返回 409；详情读取全部消息。SSE 已提供 `schema_version/audience/payload` 的 `changed` 信封，仍驱动快照重取。运行时代码保留 `visitor/seller`，目标 `guest/staff` 的显式映射待冻结。

`app/api/agent.py` 已提供 `/api/v1/services/{ref}` 下的材料、步骤反馈、授权/撤销、购买核验、确认 challenge、登记、取消/重试/交 AI、业务审核与运行归档，旧 `/api` 同等鉴权兼容。确认令牌仅在买家点击时签发，只存摘要；确认事务校验主体、版本、时效、快照 SHA、规则及权益，创建业务单、操作和人工队列。地址目前只接收带 `***` 的摘要，未实现加密地址资源；独立审批、完整履约回执、分页、生命周期和兼容门禁待完成。启动及验证见[后端说明](../../../backend/README.md)。

M1 已扩展当前 `service_tasks`，以 `(session_id, request_item_id)` 唯一约束稳定请求身份，
并新增 `task_dependencies` 物理边表、双向会话索引、自依赖 CHECK 和边唯一约束。迁移
`4d8f2c7a91e0` 只回填旧 JSON 中已有且会话内唯一的请求项；重复项和 staff 任务保持
`legacy_unresolved`。应用层在写边前校验同会话、未知引用和 DAG 无环，并在任务终态、
工作人员命令及 Agent 运行提交边界刷新确定性调度。完整验证见
[M1 验收报告](../../验证与运行/持久任务DAG验收报告-2026-10-17.md)。

## 1. 服务边界与通用合同

- 业务 API 前缀统一 `/api/v1`，JSON/SSE 字段统一 `snake_case`。当前机器合同及 Pydantic/TypeScript 类型已生成于 `docs/contracts/`，`make contracts` 可复现，`make check` 检查漂移。完整目标 `/sessions`、逐事件 Schema、原因码语义与兼容测试未全部完成，P03 仍为 Draft，冻结状态见[合同清单](../../contracts/README.md)。
- 标识为不透明 UUID；标识本身不是访问凭据。时间为 UTC RFC3339，业务日期使用 ISO 日期及政策时区；金额为整数 `amount_minor` 加 ISO 币种。
- 新建同步资源返回 `201 + Location`；命令已持久化但尚未完成返回 `202 + operation_id`；查询/幂等重放返回 `200`；不能把 `202` 展示为可靠闭环或业务完成。
- 列表使用 `cursor/limit`，默认 50、上限 100，游标绑定主体、筛选和排序。买家不能通过分页游标进入他人列表。
- 命令使用 `Idempotency-Key`；`X-Request-ID` 仅用于关联日志，不承担幂等。服务端生成缺失的请求 ID。
- 可变资源返回 `ETag` 和 `version`；更新需 `If-Match`，缺失返回 `428`，版本过期返回 `412`。接管命令沿用显式 `expected_controller_version`，冲突为 `409`。
- 输入使用明确字段白名单与长度限制，禁止 `extra`；`tenant_id/owner_id/role/user_role/controller/case_status/allowed_actions` 不能作为普通用户可写字段。

## 2. 身份与会话归属

### 2.1 Web、原生端及服务身份

| 主体 | 认证方案 | 令牌与会话处理 |
|---|---|---|
| Web 买家/卖家（工作人员） | OIDC Authorization Code + PKCE，由同域 BFF 完成交换 | OAuth 令牌保存在服务端；浏览器只持 `__Host-support_session` 的 Secure/HttpOnly/SameSite Cookie |
| iOS/Android/macOS/Windows | 系统浏览器 OIDC Code + PKCE S256，精确注册回调 | 短期 Access Token；轮换 Refresh Token 存 Keychain/Keystore/OS 安全存储 |
| 匿名访客 | 服务端创建限权 visitor principal 与高熵随机凭据 | Web 用 Cookie，原生端用限权 visitor token；仅用于 CSRF、偏好和限流，不授予业务服务记录权限 |
| Worker/集成服务 | 独立 workload identity 或受控 client credentials | audience/scope 限定到对应内部服务，无任意用户模拟权 |
| 上游回调 | Adapter 签名/mTLS 和重放保护 | 不复用买家令牌；集成配置确定租户与提供方 |

用户身份统一为 `user_role=guest|buyer|staff`，分别显示访客、买家、卖家（工作人员）。`/agent` 与 `/operations` 使用同一 `staff` 身份；审批、转派、审核、发布等由操作权限区分，不新增岗位角色。`seller` 继续表示购买凭证中的商家名称，与身份字段无关。

服务端验证 `iss/aud/exp/nbf/signature`、会话撤销、租户成员资格和权限版本。OIDC `state/nonce` 与 PKCE 请求绑定；不支持密码模式或把 IdP 密码交给 WebView。工作人员身份由服务端成员授权配置授予，注册请求不能自报 `staff` 或旧 `agent`；本阶段不引入商家入驻或组织管理页面。

`principal_type=guest|user|service` 表示认证主体类型，与产品的三类用户身份不同。Worker、集成服务和回调属于系统身份，不是产品用户角色，也不登录卖家工作台。

协调、订单、知识、规则智能体是同一受控运行中的职责，不能由客户端自报。
内部工具网关从持久委派和主运行解析主体、会话、用途授权、角色白名单与预算；
专家没有工作人员 Cookie、独立买家身份或任意用户模拟权。
Agent 委派/结果合同见[Agent §2.3](../03-智能体/Agent编排层详细设计.md#23-多智能体职责与协作合同)。

Cookie 写请求校验 CSRF token 与 Origin；CORS 使用精确允许列表，不能凭 CORS 代替授权。浏览器持久草稿可进 IndexedDB，Access/Refresh Token 不得写入 localStorage/URL。登出、吊销或角色变更会使相关事件流停止。

### 2.2 归属与匿名绑定

`sessions.owner_principal_id` 是访问归属，`controller` 是当前对话发送者，两者独立。`tenant_id` 由认证后的站点/店铺与成员关系决定，不信任请求正文。

登录后绑定流程：

1. 用户同时持有有效 guest 会话凭据和已登录身份；凭据必须来自创建该会话的浏览器/设备。
2. 服务端签发单用途绑定 challenge，关联 guest、目标账号、会话集合和过期时间。
3. `session_claim` 命令在事务中验证 challenge、锁定所有者与版本，只允许尚未绑定的 guest 会话迁移。
4. 更新所有者、撤销 guest 访问与旧授权 URL、递增权限版本，写审计事件；保留消息作者的原始身份，不改写历史。
5. 已属于其他账号的会话一律拒绝；不通过姓名、邮箱、订单号或相似聊天自动合并账户。

仅有 `session_id`、深链或推送 ID 不能绑定。跨设备需登录已有所有者账号，匿名凭据丢失不能靠猜 ID 恢复。Future 电商平台使用 `(tenant, channel, shop, encrypted_user_id)` 独立映射；跨渠道合并需双边证明与显式关联流程，默认禁止。

跨会话恢复按产品和主体区分：

- 公开支持目录与资料浏览不创建 AI 会话身份；地区、语言、最近产品和搜索偏好只保存在当前浏览器。“我的服务”和服务详情须持有效主体凭据。
- 匿名访客不创建或恢复业务服务会话；历史 guest 会话只能在登录买家后经 `session_claim` 显式迁移。
- 登录买家只有完成 `session_claim` 且明确授权后，才绑定历史会话和非敏感偏好；业务记录与偏好分别授权和删除。
- 工作人员只能恢复当前租户、店铺、队列和分配范围内的业务记录，不创建面向客户的个人记忆。
- 客户端草稿不进入身份绑定、服务端会话或审计；发送、删除、登出、接管释放或 24 小时到期时清理。

### 2.3 订单归属

用户提供订单号仅用于发起验证，不能获得订单详情或售后写权限。使用官方登录身份关联、平台签名上下文、官方验证挑战或人工凭证核验，生成有有效期和用途的 `order_access_grant`。

匿名身份只能浏览公开资料与在客户端保留未提交草稿；提交证据、创建服务、验证订单及任何售后写操作都要求买家登录，订单详情和业务执行再叠加订单访问授权。

订单访问状态为 `verification_required/pending/granted/denied/expired`。在 `granted` 前，订单查询保持 `order_lookup_status=not_checked`，对不存在、属于他人、证明错误和已过期授权统一返回不泄漏存在性的验证响应；只有当前认证主体、订单引用、会话和用途均匹配的 `order_access_grant_id` 才能调用订单详情工具。

## 3. 权限矩阵

权限采用三类用户身份 + 操作授权 + 对象条件（租户、所有者、队列、店铺、分配关系、当前版本）。默认拒绝，所有 GET、批量操作、SSE、附件下载和内部恢复接口都适用。

| 操作 | 访客 `guest` | 买家 `buyer` | 卖家（工作人员）`staff` |
|---|---|---|---|
| 查询公开支持内容 | 允许 | 允许 | 允许 |
| 创建业务服务 | 禁止 | 允许 | 禁止，不得代买家建单 |
| 会话消息/附件 | 禁止 | 本人账户所属记录 | 授权店铺/队列的会话；审批证据按该任务的必要范围读取 |
| 草稿/方案确认 | 仅本地未提交草稿 | 本人方案且身份、订单权限有效 | 可协助准备，不能代替买家确认 |
| 接管/人工发送 | 禁止 | 禁止 | 有会话处理权限；发送还需持该会话当前有效发送权 |
| 业务审批、转派、复核 | 禁止 | 禁止 | 对应操作授权与对象范围；审批按业务类型/金额/区域和禁止自批规则执行 |
| 外部业务执行 | 禁止 | 经命令服务间接发起 | 具备执行权限且审批/买家确认等前置条件有效，经命令服务间接发起 |
| 知识候选提交 | 禁止 | 禁止 | 有提交权限及来源会话/证据访问权 |
| 知识审核/评测 | 禁止 | 禁止 | 对应操作授权，且候选满足前置流程 |
| 知识发布/回滚 | 禁止 | 禁止 | 对应 publish/rollback 权限，发布须通过治理门禁 |
| 聚合指标 | 禁止 | 禁止 | 授权范围的脱敏聚合，不附带私人会话正文 |

工作人员无需为不同操作切换身份。仅有知识或指标操作权限不授予私人会话访问权；获得审批权也不自动取得会话发送权。`capabilities` 表达主体的操作范围，资源中的 `allowed_actions` 再结合对象归属、版本和业务状态计算，二者均由服务端生成。

Worker 使用独立服务凭据，只能在指定任务范围内读取数据、执行已满足审批与买家确认条件的业务，或执行已批准的治理任务；自动审批仅限政策明确预授权的裁决。它不能代替买家确认或冒充人工回复。操作权限不增加第四类用户身份。

无身份返回 `401`，已验证但缺功能权限为 `403`；无对象访问权统一 `404`，避免泄漏对象是否存在。日志可记录内部原因，但不能返回其他所有者、控制者私人信息或敏感字段。

## 4. REST 接口目录

下列输入省略通用幂等头与版本前提；输出均为角色化投影，不返回内部 State 全量。`{sid/cid/pid/oid}` 分别表示会话、业务单、方案和操作 ID。

### 4.1 认证、会话与消息

| 方法与路径（均在 `/api/v1` 下） | 输入 | 输出 / 权限条件 |
|---|---|---|
| `GET /auth/login`、`GET /auth/callback` | 服务端注册的 return path、OIDC 回调 | Web 登录跳转与 Cookie；return path 白名单 |
| `POST /auth/guest` | `client_kind/locale` | guest 身份与会话凭据，限流 |
| `GET /auth/me` | 无 | `principal_id/user_role/capabilities/permission_version`，用户身份仅 `guest/buyer/staff`，不含秘密 |
| `POST /auth/logout` | 无 | 撤销当前会话/刷新族，`204` |
| `POST /auth/claim-challenges` | 原 guest 凭据证明、`session_ids[]` | 一次性 `challenge_id`，需登录目标账号 |
| `POST /auth/session-claims` | `challenge_id` | 已绑定会话 ID 与新版本；双身份校验 |
| `POST /sessions` | `locale/product_context/channel_context/request_items[]` 的允许字段，可选 `related_service_ref` | `201 session_id/service_ref/version/service_tasks[]`；所有者由服务端设置，关联旧服务须验归属，不复制旧授权 |
| `GET /sessions` | 状态、游标 | 当前主体可访问会话列表；买家页面使用 §4.6 服务摘要，不直接生成历史聊天列表 |
| `GET /sessions/{sid}` | 无 | `BuyerSessionView`，含四轴投影和快照游标 |
| `POST /sessions/{sid}/messages` | `client_message_id/content/attachment_ids[]` | `202 message_id/sequence_no/operation_id` |
| `POST /sessions/{sid}/runs/{rid}/cancellations` | `client_cancellation_id/expected_run_version/reason` | `202 run_id/run_status/run_version/operation_id`；只取消当前 AI 运行，不删除消息或回滚业务 |
| `POST /sessions/{sid}/runs/{rid}/retries` | `client_retry_id/expected_run_version` | `202 run_id/run_attempt_id/source_message_id/operation_id`；基于原消息创建新尝试，不复制消息 |
| `POST /sessions/{sid}/feedback` | `step_id/step_version/result` | `202 operation_id`；必须对应当前已发步骤 |
| `POST /sessions/{sid}/handoffs` | 用户可见 `reason` | `202 handoff_id/handoff_status` |
| `POST /sessions/{sid}/handoff-cancellations` | `handoff_id` | 显式撤回；人工已接管则拒绝，恢复前校验 |
| `POST /sessions/{sid}/closures` | `reason` | 关闭门控通过才写 `closed`；可只退出页面，不关闭业务 |
| `POST /sessions/{sid}/satisfaction` | `invitation_id/rating/tags[]` | 每个关闭轮次一次；邀请必须属于该用户 |
| `POST /sessions/{sid}/delivery-acks` | `message_ids[]` | 仅确认授权且实际已发送的消息，`204` |
| `POST /sessions/{sid}/request-items` | `client_request_item_id/content/intent_hint` | `201 service_task`；按客户端 ID 幂等增加诉求 |
| `GET /sessions/{sid}/service-tasks` | 状态、游标 | 买家可见任务投影，不含内部依赖规则 |
| `GET /sessions/{sid}/events` | `Last-Event-ID` 或不透明 `after` 游标 | 买家 SSE，持续授权和去重续传 |
| `GET /operations/{oid}` | 无 | 该主体可见的命令状态，不泄漏上游原始错误 |

消息正文上限、附件个数、速率和单会话预算写入版本化配置，并反映到 OpenAPI。幂等请求内容摘要不一致时返回 `409 idempotency_conflict`；重复消息不能触发第二次 Agent 运行。

取消与重试均校验会话归属、当前控制权、运行/消息关系和版本。取消只撤销未发送草稿、
未完成委派和后续 AI 外发资格；已提交业务操作继续按原幂等键查询或对账。重试仅适用于
运行 `failed|cancelled` 且消息仍是可处理输入的情况，创建新的 `run_attempt_id`；
运行已经成功外发、人工已接管、会话已关闭或新消息已使输入过期时返回稳定冲突码。

### 4.2 附件与业务

| 方法与路径 | 输入 | 输出 / 约束 |
|---|---|---|
| `POST /sessions/{sid}/attachments` | multipart 文件、`client_attachment_id` | `201 attachment_id/status=quarantined`，限制体积和类型 |
| `GET /sessions/{sid}/attachments/{id}` | 无 | 扫描/处理状态与允许的预览信息 |
| `POST /sessions/{sid}/attachments/{id}/download-grants` | 用途 | 短时、绑定对象的下载授权；每次验归属 |
| `DELETE /sessions/{sid}/attachments/{id}` | 版本 | 删除/撤销申请；影响当前证据则使方案失效 |
| `POST /sessions/{sid}/media/transcriptions` | 目标音频 `attachment_id/locale`；当前为 `/transcriptions` 音频上传 | 转写本身不建消息；普通模式草稿确认，显式连续模式由前端自动提交同一消息接口 |
| `POST /messages/{message_id}/speech-renders?segment={index}` | 无客户端朗读正文；分句序号默认 0 | 当前同步返回 `200 media_id/url/status/source/text/segment_index/segment_count`；只渲染可见 `ai/human/system` 已落库分句，越界返回 422 |
| `GET /speech-renders/{media_id}` | 无 | 每次校验媒体关联消息及服务归属，返回缓存 WAV；`private, no-store`，不暴露供应方临时 URL |
| `POST /content-images/generations` | 卖家；`prompt/purpose/size/input_image?` | 只生成帮助文档、演示或宣传视觉；返回固定 `classification=non_evidence`，不接收服务、案件或证据 ID |
| `GET /content-images/{content_id}` | 卖家 | 独立目录鉴权下载，响应带 `X-TraceWeave-Content-Class: non-evidence`；不是附件接口 |
| `POST /messages/{message_id}/avatar-renders` | 已批准形象与语言配置 | `202 media_id`；不改变消息或业务状态 |
| `POST /sessions/{sid}/order-verifications` | `order_reference/verification_proof/purpose` | `202 verification_id/order_access_status`；不能用订单号枚举详情 |
| `GET /sessions/{sid}/order-verifications/{id}` | 无 | `order_access_status`；成功时返回限用途、限时的 `order_access_grant_id` |
| `POST /sessions/{sid}/order-lookups` | `order_reference/order_access_grant_id` | `order_lookup_status=found/not_found/error/not_checked`；无有效授权统一返回 `order_access_status=verification_required`，不查询也不泄漏订单存在性 |
| `POST /addresses` | 姓名、电话、地区、结构化地址 | `201 address_ref/version/masked_summary`；仅当前主体，敏感字段加密 |
| `GET /addresses`、`GET /addresses/{address_ref}` | 游标/无 | 仅返回当前主体地址的脱敏投影 |
| `PATCH /addresses/{address_ref}` | `If-Match`、允许更新字段 | 生成新版本；使引用旧版本的未确认方案失效 |
| `DELETE /addresses/{address_ref}` | `If-Match` | 撤销未来使用；已登记业务保留不可变加密快照 |
| `POST /sessions/{sid}/cases` | `intent_id/case_type/evidence_refs[]` | `201` 草稿，无外部副作用 |
| `GET /cases/{cid}` | 无 | `CaseView`、外部可公开进度 |
| `POST /cases/{cid}/proposals` | `requested_action/items/address_ref/address_version` | `201` 方案或明确缺证据；后端校验地址归属并固化不可变快照，金额/资格后端计算 |
| `GET /cases/{cid}/proposals/{pid}` | 无 | 方案版本、脱敏摘要、`approval_status`、有效期和确认要求 |
| `POST /cases/{cid}/confirmation-challenges` | `proposal_id/proposal_version/proposal_hash` | 仅在审批通过或无需审批时签发当前所有者的 `confirmation_id/token/expires_at`；旧 challenge 失效 |
| `POST /cases/{cid}/confirmations` | `proposal_id/proposal_version/confirmation_token/proposal_hash` | `202 operation_id/case_status=recorded`，绑定当前所有者 |
| `POST /cases/{cid}/cancellations` | `reason` | `202 operation_id`；已提交时等待外部取消结果 |
| `GET /cases/{cid}/history` | 游标 | 用户可见的状态变更和来源说明 |

当前 TTS 音频缓存哈希输入为版本 3、`provider/model/voice/rate/pitch/volume/instruction/format/sample_rate/text`；
授权媒体 ID 的哈希输入为版本 3、`message_id/segment_index/audio_key`。
sidecar 保存关联消息、服务、分句序号/总数与音频缓存及供应方参数；规范分句文本通过渲染响应返回。分句生成仍等待完整回复落库，不代表 token 流式回复。
供应方返回的临时 URL 仅由后端拉取并校验 Content-Type、WAV 和大小，浏览器不接触模型
密钥。DashScope 直连使用独立 TTS 密钥。未配置返回 `SPEECH_NOT_CONFIGURED`，供应方或
网络异常返回 `SPEECH_PROVIDER_UNAVAILABLE`；自动播报不得切换异音色，手动朗读可明确
回退浏览器语音，但不能把回退标为云端 TTS。缓存清理与保留期任务仍须在数据生命周期阶段补齐。

主办方音频透传统一携带 `x-model-provider: dashscope_audio`。ASR 的 `parameters.format` 从上传 MIME
映射为 `webm/wav/mp4/ogg/mp3`；只有 WAV 从 RIFF 头读取真实采样率，压缩格式不伪报 16 kHz。
转写接口只返回草稿，不创建消息。2026-10-16 实网中，TTS 返回 400 Provider 配置缺失、ASR 返回
403，因此保持 `SPEECH_PROVIDER_UNAVAILABLE/ASR_PROVIDER_UNAVAILABLE`，不宣称成功。

生图文件保存在 `GENERATED_CONTENT_DIR`，不进入 `UPLOAD_DIR`、`Attachment`、`Evidence`、
`GateDecision` 或业务单。sidecar 同时固定 `evidence_eligible=false` 与 `decision_eligible=false`；
篡改或缺失 sidecar 时下载失败。生图 Provider 没有订单、质保、退款或案件写权限。

确认 token 只通过当前用户的 challenge 响应交付，不进入 SSE、审计、日志或 URL。买家页面临时保留到确认/过期，刷新后重新申请，不从只存摘要的数据库“找回”明文。审批未通过时签发或消费确认返回 `409 approval_required`。订单验证与最终确认的要求见[L3 设计](./L3业务闭环与外部系统集成设计.md)。

地址资源只用于当前主体选择和修改。删除会撤销后续使用并使引用该版本的草稿/未确认方案失效；已经 `recorded` 的业务单为履约和审计保留方案中的加密快照，不能因地址资源更新或删除而静默改写。任何地址变化都必须生成新方案、重新审批（如需要）并重新确认。

系统不建设真人视频客服、WebRTC 信令、STUN/TURN、短时通话凭据或录制 API。人工接管复用受鉴权的消息与附件合同，媒体处理服务不得获得订单、退款或其他业务写权限。

### 4.3 卖家工作台与集成

`/agent/*`、`/approvals`、`/knowledge/*` 和 `/operations/metrics` 按同一工作人员身份执行操作授权。保留这些资源路径和既有 `AgentSessionView`/`agent` audience 命名，表示会话处理模块与数据投影，不表示另一类用户身份。

| 方法与路径 | 输入 | 输出 / 约束 |
|---|---|---|
| `GET /agent/sessions` | 队列、渠道、四轴筛选、游标 | 仅授权队列 |
| `GET /agent/sessions/{sid}`、`GET /agent/sessions/{sid}/events` | 快照/流游标 | 客服投影，逐对象授权 |
| `GET /agent/queue-events` | 授权队列、游标 | 客服队列事件，不与买家流混用 |
| `GET /agent/service-tasks` | 队列、状态、SLA、游标 | 授权队列的任务投影，含租约和到期状态 |
| `POST /agent/service-tasks/{tid}/claims` | `expected_version` | 原子领取带期限租约；不自动接管对话 |
| `POST /agent/service-tasks/{tid}/lease-renewals` | `expected_version` | 有上限续租；已过期租约返回冲突并重新排队 |
| `POST /agent/service-tasks/{tid}/resolutions` | `resolution_code/resolution_summary/evidence_refs/expected_version` | 结构化人工办结；校验任务类型、证据和关联业务状态 |
| `POST /agent/service-tasks/{tid}/transfers` | `target_queue_id/reason/expected_version` | 受权转派并保留 SLA 与审计 |
| `GET /approvals` | 队列、状态、SLA、游标 | 当前工作人员具有审批操作授权的待办投影 |
| `POST /agent/sessions/{sid}/takeovers` | `expected_controller_version` | 原子取得发送权或 `409` |
| `POST /agent/sessions/{sid}/releases` | `expected_controller_version/reason` | 校验未决项后释放；不能隐式完成工单 |
| `POST /agent/sessions/{sid}/messages` | `client_message_id/content/expected_controller_version` | 同一消息序列，发送时再次检查 |
| `POST /services/{ref}/internal-drafts`、`POST /services/{ref}/internal-drafts/{id}/send` | 内容、服务/工作项/草稿版本 | 当前实现的工作人员私有草稿保存与确认发送；交接包或证据变化后拒绝旧草稿 |
| `POST /services/{ref}/work-item-actions` | `action_id/expected_version/expected_work_item_version` | 当前实现按交接包选项执行，禁用原因在服务端再次校验 |
| `POST /services/{ref}/work-item-resolution` | `resolution_code/resolution_summary/evidence_refs/resolved_task_ids` 及服务/工作项版本 | 当前实现的结构化办结；未决任务、业务单、缺失材料或证据不满足时拒绝 |
| `POST /agent/sessions/{sid}/fact-corrections` | 字段、值、证据、原因、版本 | 新证据版本，依赖方案失效；禁止无来源改资格 |
| `POST /agent/cases/{cid}/claims` | 当前版本 | `human_reviewing`，仅用于 assisted 代办或异常复核，不自动接管对话 |
| `POST /approvals/{approval_id}/decisions` | `proposal_hash/decision/reason/expected_version` | 写 `approved/rejected`，校验审批 scope、限额、租约与禁止自批 |
| `POST /agent/cases/{cid}/external-evidence` | `external_ref/evidence_refs/verification_method` | 验证任务，不直接写完成状态 |
| `POST /agent/cases/{cid}/reconciliations` | `reason` | 排队对账，不任意重试外部写 |
| `POST /knowledge/candidates` | 问答、条件、`session_id/evidence_refs` | `201 submitted`，提交者须有该会话权限 |
| `GET /knowledge/candidates`、`GET /knowledge/candidates/{id}` | 筛选/游标 | 治理权限内候选 |
| `POST /knowledge/candidates/{id}/reviews`、`/evaluations` | 审核决定/冻结评测配置 | 新审核记录/评测任务，独立权限 |
| `POST /knowledge/releases`、`POST /knowledge/releases/{id}/rollbacks` | 清单哈希/回滚原因 | 已通过全部门禁才发布/回滚 |
| `GET /operations/metrics` | 已允许聚合维度 | 无原始会话和私人数据 |
| `POST /integrations/{provider}/webhooks` | 原始回调、验签头 | 持久化 Inbox 后 ACK |
| `GET /integrations/capabilities` | 业务类型/渠道 | 脱敏能力矩阵；不返回凭据 |

`/operations/metrics` 是静态路由，必须在 `/operations/{oid}` 参数路由之前注册并分别授权，避免 FastAPI 路由匹配混淆。

公开支持路径为 `GET /support/services|search|categories|products|products/{id}|resources|contacts`，读取版本化公开投影；订单、质保和服务进度复用受保护业务 API，不进入公开投影。客户端路径为 `POST /clients`、`POST /clients/{id}/push-subscriptions`、`DELETE /clients/{id}/push-subscriptions/{sub_id}`、`GET /clients/session-bootstrap`；注册与订阅绑定当前主体，bootstrap 只返回其可访问会话。外部平台消息渠道不进入当前 API 合同，边界见[冻结与退出范围清单](../../范围与总体设计/冻结与退出范围清单.md)。

### 4.4 关键响应 Schema

```json
{
  "request_id": "req_example",
  "operation_id": "op_example",
  "case_id": "case_example",
  "case_status": "recorded",
  "version": 3,
  "integration_mode": "sandbox",
  "status_url": "/api/v1/operations/op_example"
}
```

`CaseView` 必含：`case_id/case_type/case_status/approval_status/version/integration_mode/fulfillment_stage/user_summary/next_step/external_refs/completed_at`；买家隐藏操作账本、审批人内部信息、地址原文和原始回执，客服增加已授权审计摘要。

会话快照包含 `schema_version/state_version/stream_id/snapshot_cursor/automation_outcome/handoff_status/conversation_status/service_tasks[]/cases[]/active_case_id`，四轴与审批枚举从权威 Schema 生成，不能再产生单一“终态”字段。

`RunView` 必含：
`run_id/source_message_id/run_status/run_version/run_attempt_id/public_stage/
started_at/updated_at/finished_at/cancellable/retryable/allowed_actions/failure_code`。
`public_stage` 只能为
`accepted/understanding/confirming_product/searching_guidance/checking_order/
checking_policy/preparing_next_step/waiting_user/waiting_human/finished`；
买家投影不含内部 Agent、节点、工具参数、模型和重试计数。

[冻结与退出范围清单](../../范围与总体设计/冻结与退出范围清单.md)中的旧动作接口和假完成语义不提供兼容实现，也不作为未来客户端合同；当前客户端只消费新 API 的强类型业务单和操作投影。

### 4.5 错误 Schema

使用 RFC 9457 `application/problem+json`：

```json
{
  "type": "urn:anker-support:problem:confirmation_expired",
  "title": "确认信息已过期",
  "status": 409,
  "detail": "请重新查看最新方案并确认。",
  "instance": "urn:request:req_example",
  "code": "confirmation_expired",
  "request_id": "req_example",
  "retryable": false,
  "errors": []
}
```

`code` 是稳定机器码，`errors[]` 使用 `pointer/code/message`，不能回显秘密或敏感原始输入。公共错误包括：

| HTTP | code 示例 | 客户端行为 |
|---|---|---|
| 401/403/404 | `authentication_required/permission_denied/resource_not_found` | 登录或退出受限页面 |
| 409/412/428 | `idempotency_conflict/controller_conflict/approval_required/confirmation_expired/state_conflict/version_mismatch/precondition_required/run_not_cancellable/run_not_retryable/run_superseded` | 获取最新状态；不能盲重试 |
| 413/415/422 | `payload_too_large/unsupported_media/validation_failed` | 修正输入 |
| 429 | `rate_limited` | 遵守 `Retry-After` |
| 502/503/504 | `dependency_failed/service_unavailable/dependency_timeout` | 先查 `operation_id`；仅按 `retryable` 和幂等规则行动 |

若后台操作已持久化而上游结果未知，操作资源为 `unknown`，不返回一个暗示“重新建单”的业务失败。当前查询的 HTTP 成功和领域状态必须分开。

所有 `code`、规则 `reason_code` 和状态迁移原因必须先登记到 `docs/contracts/reason_codes.yaml`，包含所属域、稳定语义、角色可见性、HTTP 映射和废弃版本；该文件缺失前本文示例只属于设计候选。

### 4.6 我的服务与沟通记录读取

以下为 v3 体验配套的完整目标合同，尚未全部冻结到 OpenAPI。当前通过 `/api/v1/services` 和 `/api/v1/services/{ref}` 实现授权列表与详情，旧 `/api` 为兼容入口；未实现这里的分页/游标和完整字段合同。“我的服务”是买家聚合投影，本阶段一项服务对应一个会话。

| 方法与路径（均加 `/api/v1`） | 输入 | 输出 / 约束 |
|---|---|---|
| `GET /buyer/services` | 可选 `status_group/query/cursor/limit` | `items: BuyerServiceSummary[]/next_cursor`；只返回当前主体所属服务，无完整消息 |
| `GET /buyer/services/{service_ref}` | 随机导航引用 | 授权后的 `BuyerSessionView`；包含内部 API 所需 `session_id`、服务摘要、当前任务与近期消息页 |
| `GET /sessions/{sid}/messages` | 可选 `before_cursor/limit` | `MessagePage`；按 `sequence_no` 向前分页，页内升序 |
| `GET /agent/sessions/{sid}/messages` | 可选 `before_cursor/limit/query/around_message_id` | 授权消息页与匹配定位；搜索/定位与普通翻页互斥，结果不得越过当前会话/队列范围 |

`/buyer/services` 是受保护业务 API，与公开支持内容不同。前端路由 `/support/services` 必须要求买家登录；visitor/guest 不获得列表或任何服务对象访问权。

- `service_ref` 为后端独立生成的随机 UUID，与 `session_id` 不同，绑定 `(tenant_id, session_id)`，不可由客户端指定。不含订单、姓名或问题文本，也不是可用于授权的凭据或外部工单号。
- 无权限、不存在或已过期的导航引用统一返回不泄漏存在性的 `404`；未登录/身份过期按认证规范返回 `401`。消息、附件和 SSE 仍逐对象授权，不能凭引用绕过检查。
- 创建服务、首个请求项和导航引用同事务登记；创建重试使用同一 `Idempotency-Key`。新增服务不清理、关闭或覆盖旧会话。
- 摘要字段以[前端设计 §8.2](../02-产品与前端/前端原型设计.md#82-买家投影)为准，包括问题标题、状态、下一步、最近已发送公开回复、最新进展、未完成项数和版本。当前 `/services` 使用可空 `latest_reply`；它不得拼接内部消息、未发送候选或客服备注。`status_group=needs_user/processing/ended` 为展示投影，不替代四轴；只有 Closure Gate 已关闭的服务可归为 `ended`，结果须区分解决、分流、拒绝和取消。
- 摘要与主动作由同一版本的领域投影生成；客户端提交动作仍须验证版本、审批及确认等前置条件，不能根据按钮可见直接执行。完整“我的服务”列表支持需要用户处理优先等排序；首页轻量区按进行中/已结束分组后取最近三条，不据此改变领域状态或动作权限。
- 列表/消息默认每页 50 条，上限 100；游标绑定主体、租户、角色、查询条件，单服务消息游标还绑定会话。消息游标与事件游标不能混用，过期后重新查询对应页。`query` 仅检索授权范围，不能进入 URL 页面导航或普通访问日志。
- 快照中的 `messages` 只包含截至 `snapshot_cursor` 的近期页，并提供 `older_messages_cursor/has_more_messages`；之后的消息从 SSE 接收。历史加载与实时消息按 `message_id/sequence_no` 合并，避免重放重复。
- 客服处理摘要从事实、排障反馈、已发送消息和业务待办生成；摘要必须携带覆盖序号、来源引用和版本。承诺无来源、时间未约定或履行状态缺少证据时明确标注，禁止补造。定位原文时再次鉴权。

## 5. 关系模型与约束

### 5.1 ERD

```mermaid
erDiagram
    TENANT ||--o{ PRINCIPAL : contains
    PRINCIPAL ||--o{ IDENTITY : authenticates
    PRINCIPAL ||--o{ AUTH_SESSION : signs_in
    PRINCIPAL ||--o{ MEMBERSHIP : grants_roles
    PRINCIPAL ||--o{ SESSION : owns
    SESSION ||--o{ MESSAGE : contains
    SESSION ||--o{ ATTACHMENT : owns
    SESSION ||--o{ AGENT_RUN : executes
    AGENT_RUN ||--o{ AGENT_DELEGATION : dispatches
    SERVICE_TASK ||--o{ AGENT_DELEGATION : targets
    AGENT_DELEGATION ||--o{ DELEGATION_ATTEMPT : retries
    AGENT_DELEGATION ||--o| AGENT_RESULT : accepts
    AGENT_DELEGATION }o--o{ AGENT_RESULT : depends_on
    SESSION ||--o{ HANDOFF : coordinates
    SESSION ||--o{ SERVICE_TASK : tracks
    SESSION ||--o{ CASE_RECORD : tracks
    SERVICE_TASK }o--o{ CASE_RECORD : relates
    PRINCIPAL ||--o{ ADDRESS : owns
    CASE_RECORD ||--o{ PROPOSAL : versions
    PROPOSAL ||--o{ CONFIRMATION : confirms
    PROPOSAL ||--o{ APPROVAL : authorizes
    CASE_RECORD ||--o{ OPERATION : executes
    CASE_RECORD ||--o{ EXTERNAL_REFERENCE : links
    CASE_RECORD ||--o{ ENTITLEMENT_RESERVATION : consumes
    OPERATION ||--o{ RECEIPT : proves
    SESSION ||--o{ STREAM_EVENT : projects
    STREAM_EVENT ||--o{ OUTBOX : dispatches
    SESSION ||--o{ KNOWLEDGE_CANDIDATE : sources
```

Inbox、幂等表、审计、订单访问授权、队列授权、知识版本与 Checkpointer 另见字段表，不以图中省略表示不需要。

### 5.2 表与索引

所有业务表有 `tenant_id/id/created_at`；可变聚合有 `version/updated_at`。除明确全局公有资源，关联使用 `(tenant_id,id)` 复合外键，不能仅凭 UUID 跨租户引用。

| 表 | 核心字段 | 唯一约束 / 关键索引 |
|---|---|---|
| `principals/identities` | guest/user/service 类型、OIDC issuer/subject、停用状态 | `(tenant_id,issuer,subject)`；guest 凭据只存摘要 |
| `auth_sessions/memberships/queue_grants` | token 摘要、刷新族、过期/撤销、user_role、操作权限及队列/店铺 scope | token 摘要唯一；成员 scope 唯一 |
| `claim_challenges` | guest、目标主体、会话范围、过期/消费 | nonce 摘要唯一，一次消费 |
| `sessions` | owner、service_ref、可选 related_session_id、conversation 状态、controller、controller_version、state_version、next_message_seq | `(tenant_id,service_ref)` 唯一；owner/updated_at、队列/等待时间索引；关联会话使用租户复合外键并验归属 |
| `messages` | session、sender、client_message_id、sequence_no、content、delivery_status | `(tenant_id,session_id,client_message_id)`（非空）、`(tenant_id,session_id,sequence_no)` |
| `session_summaries` | session、用途/角色、version、covered_through_sequence_no、source_refs、摘要、失效状态 | `(tenant_id,session_id,purpose,version)`；派生缓存，可重建，不替代消息和领域事实 |
| `attachments/evidence` | session、对象键、摘要、扫描状态、保留期、来源定位/证据版本 | 对象键唯一；复合外键防跨会话挂载 |
| `media_jobs` | session/message/attachment、媒体类型、处理状态、缓存键、时间点证据与失败码 | 关联对象逐次鉴权；不包含真人视频会话、通话凭据或录制策略 |
| `agent_runs/run_attempts/task_records` | session、输入消息、run/version/status/cancel_version/public_stage、各 attempt/lease/失败码、graph/schema/plan 版本、计划引用、共享预算、automation_outcome、audit_cursor | 每消息至多一个逻辑主运行、其下多次尝试；每会话至多一个活动 AI 主运行；取消/失败后重试不复制消息或领域任务 |
| `agent_delegations/delegation_dependencies` | parent_run、session、service_task、agent_role/version、task_kind、input_hash/证据版本、控制/父租约版本、状态、deadline、budget/checkpoint/result 引用；依赖结果及版本 | `(tenant_id,parent_run_id,service_task_id,agent_role,task_kind,input_hash)` 唯一；复合外键确保同会话任务/结果；依赖无环由服务校验；待领取/到期索引 |
| `delegation_attempts/agent_results` | 委派、attempt_no、lease_epoch/expiry、Provider/Prompt/Schema 版本、结果引用/候选、用量、错误；唯一生效结果 | 尝试序号唯一、各次历史留存；每委派至多一个已接纳结果；只接受当前租约/输入/控制版本，迟到结果只留尝试审计 |
| `run_budgets/tool_runs` | 主运行、预留/已耗额度、deadline；委派/attempt、工具、输入哈希、source_version、结果/错误引用、用量 | 总额度原子预留/结算；工具请求 ID 去重，失败用量不清零；无密钥、无敏感 payload 全文 |
| `service_tasks/task_dependencies/task_case_links` | session、request_item、产品/订单行/来源消息、intent、plan/evidence version、mutex、status/outcome、invalidated 原因、解决证据；依赖边与业务单关联 | 当前 `(session_id,request_item_id)`、边唯一/自依赖 CHECK、会话正反向索引已实现；目标租户复合约束及 task_case_links 待补 |
| `handoffs` | session、状态、队列、assignee、controller_version、lease_expires_at、first_response_due_at、resolution_due_at、escalation_level | 每会话至多一个活动交接，使用部分唯一索引；租约/SLA 到期索引 |
| `handoff_packages` | 当前实现的不可变交接快照：四态事实、附件引用、步骤、诊断、未决任务、业务状态、失败委派、可执行选项与证据版本 | `(session_id,version)` 唯一；按 session 查询 |
| `staff_work_items` | 当前实现的队列、owner、状态、租约、首响/解决期限、升级级别、交接包、结构化办结与版本 | 每会话至多一个 `queued/active` 工作项的部分唯一索引；租约、首响和解决到期索引 |
| `internal_drafts` | 当前实现的工作人员私有草稿、工作项/交接包/证据版本、状态与版本 | 工作项、session 及状态索引；不进入买家详情、消息或 SSE |
| `order_access_grants` | principal、订单引用、验证方法、scope、expires_at | 主体/订单/用途索引，验证材料引用不可缺失 |
| `addresses` | owner、加密字段、masked_summary、version、revoked_at | 所有者/状态索引；日志、事件和模型上下文禁止地址原文 |
| `cases` | session、intent、类型、状态、approval_status、parent_case_id、版本、接入模式、完成政策版本 | session/状态索引；不强制一个会话只有一单 |
| `proposals` | case、version、规范业务快照、address_ref/version、加密地址快照、hash、expires_at | `(tenant_id,case_id,proposal_version)`；已登记后不跟随地址资源变化 |
| `confirmations` | proposal、principal、token_hash、used_at、command_id | token_hash 唯一；每主体/方案有效确认唯一 |
| `approvals` | proposal_hash、审批规则、status、actor、decision、lease/SLA、expires_at | 同方案/规则/审批者唯一；数据库+服务校验禁止自批 |
| `operations` | case、step、idempotency_key、request_hash、status、外部引用、attempt_count、next_retry_at | `(tenant_id,idempotency_key)`；待处理状态/重试时间索引 |
| `idempotency_records` | principal、route_scope、key、request_hash、response_ref、expires_at | `(tenant_id,principal_id,route_scope,key)` |
| `external_references/receipts` | provider、external_id、case/operation、状态版本、证据摘要 | `(tenant_id,provider,external_id,reference_type)`；回执事件键唯一 |
| `entitlements/reservations` | 订单行、权益类型、币种、额度/数量、已占用/已消费、case | 权益域唯一；同权益事务行锁，金额/数量非负 |
| `inbox` | provider、external_event_id、body_hash、verified_at、processed_at | `(tenant_id,provider,external_event_id)` |
| `stream_events/outbox` | audience、stream_id、event_id、state_version、payload、lease、attempt、next_retry_at | `(tenant_id,stream_id,event_id)`；Outbox 逻辑事件/目的地唯一 |
| `audit_events/satisfaction_invitations` | actor、对象、原因、来源/关闭轮次 | 审计仅追加；每 session/closure_version 最终邀请唯一 |
| `knowledge_candidates/releases` | 来源会话、证据、状态、审核、清单哈希 | 发布版本唯一；候选与发布索引隔离 |

枚举、非负数、必需字段使用 DB CHECK/NOT NULL；跨行总额、状态边、确认主体归属使用同事务服务校验，不能误称一个 CHECK 就能覆盖跨表条件。建议 PostgreSQL RLS 作为纵深隔离；运行账户不得拥有 BYPASSRLS，后台服务同样设置经过验证的租户上下文。

## 6. 事务与恢复

### 6.1 事务边界

| 命令 | 同一个 PostgreSQL 事务内 | 事务外 |
|---|---|---|
| 买家发消息 | 授权、幂等、锁 session 分配 sequence、message、run 命令、角色事件、Outbox | 模型/检索 |
| 用户取消运行 | 锁 session/run、校验归属/版本/控制权、递增取消版本、撤销未发送草稿、取消未完成委派、运行/阶段事件与审计 | 尽力取消模型/只读调用；已提交业务操作继续查询/对账 |
| 用户重试运行 | 锁 session/run、校验 `retryable` 与最新输入/控制权、创建 attempt、复用仍有效的只读结果引用、事件与审计 | 模型/检索；不得复制 message 或重放已有业务写 |
| AI/人工发消息 | 校验 controller_version、写消息与角色事件、Outbox | 实际网络投递 |
| 接管/释放 | 锁 session、校验版本、改 controller/handoff、撤销主运行草稿、标记未完成专业委派取消、事件/审计 | 尽力取消在途模型/只读查询；无法取消的迟到结果不合并 |
| 专业委派领取/预算 | 校验主运行/依赖/权限与版本、委派租约、原子预留主预算、尝试记录 | 专家模型/只读工具调用 |
| 专业结果接纳 | 校验当前父/子租约、输入/控制/依赖版本及来源、结果去重、受控 reducer、用量结算与结果引用事件/Outbox | 唤醒协调主图；不直接外发或提交业务 |
| 业务审批 | 锁定方案、校验审批者 scope/租约/禁止自批、写 approval 与 case 状态、审计和 Outbox | 通知买家确认 |
| 业务确认 | 消费有效确认、再次校验 `approved/not_required` 与方案哈希、权益、case、operation、幂等响应、审计、Outbox | 外部 API |
| 人工任务办结 | 锁 service_task、校验领取者/版本/证据与关联业务状态、写 resolution 和 Outbox | 非事务外通知 |
| 回调应用 | Inbox 去重、校验迁移、operation/case/权益、receipt、角色事件、Outbox | 必要的外部回读 |
| 知识发布 | 门禁状态与 manifest、发布指针、事件 | 索引先构建完整，再切指针 |

上传先流式限制字节数并写隔离对象，再登记元数据；扫描通过后才可推理/预览。对象存储和 DB 不假定原子，后台清理未关联孤儿对象，禁止把上传成功等同已可用。

### 6.2 Outbox/Inbox 与顺序

Worker 用短事务 `FOR UPDATE SKIP LOCKED` 领取 Outbox，写租约后在事务外发送；租约过期允许重领，ACK 前崩溃可能重复投递。下游按事件 ID/操作 ID 去重。

同一会话内消息序号在 session 行锁内递增，保证提交顺序。不能用不受控自增序列假定提交顺序；不同会话不承诺全局顺序。事件分别给买家、客服授权 audience 分配流序号，角色过滤不能把内部事件空壳发送给买家。

每个流只推进已提交且无未处理前序缺口的事件；多个 Worker 的同流派发需分区串行或租约互斥。SSE 断线仅重放持久事件，客户端用 `(stream_id,event_id)` 去重。

专业委派使用内部持久事件，不将 Agent 名称、工具参数或结果全文投递给买家。
协调主图恢复时只接纳同一主运行的有效依赖结果；父运行重领需重新绑定子任务租约，
并在同一事务校验 session 控制版本，不能让旧专家继续写回。
结果事件重复投递不重复调度已完成委派或发送回复。

### 6.3 发送权的线性化点

产品自有 Web 消息以“授权检查与消息提交在同一 session 行锁事务内”为发送裁决点：接管先提交则旧 AI 消息被拒绝；AI 消息先提交则属于接管前消息，网络延迟到达不算新的越权生成。

外部渠道在实际发送前重验版本。已发出的 HTTP 请求无法撤回，因此接管先进入 `requested` 冻结新外发，等待已领取发送操作获得明确回执或进入人工核查后才完成接管；不保证取消一个已进入上游的请求。未知投递状态保留在交接包，不能重复发送。

### 6.4 Checkpoint 与领域数据

LangGraph 的 Checkpointer 使用生产持久化实现；thread ID 由服务端生成并绑定会话/运行，不能由请求任意指定。Checkpoint 保存业务对象 ID、已读版本和结构化候选，不充当业务事实来源。

消息记录保存沟通过程，State 保存当前处理进度，两者通过 `session_id` 关联。原始消息按生命周期策略保留；State 只保留当前输入、任务/业务引用、必要事实、步骤和摘要引用。模型上下文由本轮节点按预算组装为“当前已核验状态 + 近期消息 + 必要摘要/来源片段”，不默认加载全部历史或序列化整个 State。

摘要的角色用途、覆盖消息序号、来源和版本必须明确。事实被更正、来源删除或权限变化后使相关摘要失效；压缩不得删除原消息，摘要不得覆盖领域真值。恢复时重验引用，按需获取历史，并重置本轮图片集合、临时输出与一次性反馈，避免旧反馈推进两次。摘要与 Checkpoint 遵循来源的删除和保留规则，不单独延长敏感数据生命周期。

即使 Checkpoint 与业务库均为 PostgreSQL，也不假设默认 saver 与领域事务共用事务。图节点调用命令服务返回稳定 `operation_id`；若保存 Checkpoint 前崩溃，重跑时由幂等账本得到原操作。恢复时重新鉴权、读取最新业务/发送权，避免旧快照覆盖新回调。节点中 `interrupt()` 前不能执行没有幂等保护的副作用。

## 7. SSE 认证与重连

- Web 同域 Cookie 可使用原生 EventSource；原生端 Bearer 使用支持 Authorization header 的 fetch 流解析器，不能把 token 拼到 URL。
- GET 流连接时校验身份、对象归属与角色；权限撤销/过期后断流。周期性校验或权限变更事件使长连接不会永久持有旧权限。
- 响应 `text/event-stream`，设置禁止代理缓冲和缓存，发送无敏感内容的心跳。事件含 `stream_id/event_id/schema_version/state_version/occurred_at/payload`。
- 快照与 `snapshot_cursor` 在一致读取事务中获取；从该游标继续订阅，覆盖快照与建连之间的事件。
- 游标绑定主体、角色、租户、会话和权限版本；过期返回 `410 cursor_expired`，客户端重新取快照。切换身份清空游标和受限缓存。
- `delivered` 仅由客户端或平台正式回执确认，不由 SSE 写入 socket 推断。

事件 payload 不能使用无约束空对象。冻结的最小事件目录如下，完整字段由 `docs/contracts/events/*.schema.json` 维护：

| `event_type` | 最小 payload | audience |
|---|---|---|
| `message_created` | `message_id/sequence_no/sender_type/delivery_status` | buyer、agent |
| `run_status_changed` | `run_id/run_attempt_id/source_message_id/run_status/run_version/cancellable/retryable/allowed_actions/failure_code` | buyer 脱敏、agent |
| `public_stage_changed` | `run_id/run_attempt_id/public_stage/previous_public_stage/run_version` | buyer、agent |
| `service_task_changed` | `task_id/task_status/outcome/version` | buyer、agent |
| `approval_status_changed` | `case_id/proposal_id/approval_status/version/next_step` | buyer 脱敏、agent |
| `case_status_changed` | `case_id/case_status/approval_status/fulfillment_stage/version` | buyer 脱敏、agent |
| `handoff_status_changed` | `handoff_id/handoff_status/controller/controller_version` | buyer 脱敏、agent |
| `service_context_changed` | `changed_fields/reason_codes/version` | agent |
| `queue_item_changed` | `queue_item_id/priority/assignee_id/lease_expires_at/sla_status/version` | agent |
| `media_job_changed` | `media_id/media_type/status/failure_code` | buyer、agent |
| `run_archive_ready` | `run_id/archive_id/manifest_version/redaction_level/content_sha256` | agent |
| `heartbeat` | `server_time` | buyer、agent |

买家 reducer 只接受当前 `run_id/run_attempt_id/run_version` 的运行和阶段事件。
取消、失败、人工接管或新尝试后，旧阶段/旧回复事件即使迟到也不能覆盖当前投影。
工作人员流可通过独立授权读取专业结果摘要；运行归档只从已持久事件和结果引用生成，
不把内部事件空壳、Prompt、思维链或敏感材料原文发送给买家。

同一 schema major 只允许增加可选字段或事件类型；删除、改名、改变含义必须升 major。客户端兼容当前及上一 minor 90 天；major 迁移双流 30 天。SSE 可重放投影保留 7 天，过期返回 `410 cursor_expired` 并重取快照；业务审计按独立生命周期保留。上述值由 ADR-019 管理，P03 冻结前必须完成容量、隐私和故障注入复核。

## 8. 迁移、保留与运维合同

采用 SQLAlchemy + Alembic 版本化迁移；SQLite 仅供轻量开发，不用于证明行锁、RLS、并发唯一约束或真实 Outbox 可靠性。

1. **扩展**：创建身份、所有者、四轴、业务单、操作账本和事件表；暂时保留旧 DTO 转换层。
2. **回填**：旧内存会话没有可信所有者，不能开放任意认领；只允许隔离 Mock 数据迁移或由已验证映射导入。
3. **迁移校验**：按新模型比对消息数、序号和业务结果；无法确定真实办理结果的历史记录标记为待核查，不生成旧接口兼容投影。
4. **切换**：新旧 Router 共用认证/授权依赖，受控发布 `/api/v1`；禁用匿名访问旧状态、动作、上传和 SSE。
5. **收缩**：消费者迁移完成后删除旧终态/接管字段；删除前检查所有前端、渠道和回放消费者。

前端 v2 fixture 和岗位测试身份已删除。实际账号使用 `visitor/buyer/seller`，三类身份与统一卖家导航已实现；目标合同 `guest/buyer/staff` 是同一产品身份的待冻结命名。旧演示数据未迁入业务库，不在产品中提供岗位切换器。

迁移脚本保存校验和、schema 版本及回填报告；大索引采用独立并发建索引步骤。先备份，再在空库和代表性旧库演练升级/恢复；已有真实副作用的业务数据不通过回滚数据库撤销，应用回滚应保持兼容字段并使用向前修复。

当前已有 PostgreSQL 持久会话，比赛改造不重新迁入旧内存 Mock。新增事实、运行、
订单授权、方案/确认、业务单和队列时，扩展现有 `service_tasks` 并回填稳定请求项，
保存原消息/附件/归属。四轴是领域状态，旧 `status/handoff` 只由统一 reducer 投影，
Task 更新不得覆盖人工排队或接管。应用回滚后未结新案件转人工，不交旧 FAQ Worker
自动处理。分步迁移与代码落点见[升级实施方案](../01-方案与实施/售后智能体升级改造实施方案.md#9-数据库增量设计与迁移)。

`4d8f2c7a91e0` 已按“扩展—保守回填—约束—切换”执行：唯一旧身份回填为 `resolved`，
无法确定的记录不伪造；空库升级、`head -> c5e7a9b1d230 -> head` 往返、代表性旧数据
升级及 `alembic check` 已在隔离 PostgreSQL 数据库通过。降级只撤销 M1 新表/列/约束，
不把无法确定的请求身份写回 JSON。

### 8.1 保留与删除

默认值继承[系统总体设计](../../范围与总体设计/系统总体设计.md#14-数据隐私与跨会话保留)，并落实为版本化生命周期策略：

| 数据 | 默认 TTL / 保留期 | 到期动作 |
|---|---:|---|
| 公开支持模块浏览器偏好 | 最后使用后 180 天 | 客户端删除 |
| 历史 guest 会话与附件 | 不新增；只允许登录后显式迁移或按批准清理期限删除 | 迁移归属并撤销 guest 访问，或删除会话、附件与衍生缓存 |
| 登录买家非敏感偏好 | 最后授权/使用后 180 天 | 删除偏好，不连带删除业务记录 |
| 普通会话 | 关闭后 180 天 | 删除或不可逆去标识化；保留关联业务单最小引用 |
| 业务单、确认、操作、回执与审计 | 业务单关闭后 730 天 | 删除或按获批政策归档；争议/法定冻结除外 |
| 客服/买家未发送草稿 | 最后编辑后 24 小时 | 客户端或草稿服务删除 |
| 幂等记录 | 至少覆盖最长提交、取消和对账窗口，默认 180 天 | 保留不可逆摘要用于防重复，不保留原请求敏感正文 |

删除请求 24 小时内确认受理，在线主库、对象、缓存、候选和索引 7 天内清理；加密备份在 35 天轮换窗口内淘汰。法定/争议冻结必须保存依据、批准人和到期时间。未知外部结果对应的幂等、操作和回执不能在对账完成前过期。

### 8.2 安全与恢复

- 上传先流式限制字节数并写隔离对象，再校验扩展名、MIME、魔数、解压炸弹、恶意内容和隐私；全部通过后才可推理或预览。
- TLS 1.2+ 保护传输；数据库、对象与备份使用托管密钥加密，敏感字段使用字段级加密/令牌化，密钥只来自 Secret Manager/KMS。
- 外部文档、OCR 与网页内容均是不可信数据；提示注入不能扩大模型工具白名单、主体权限、网络目标或数据范围。
- 限流基线为公开查询 120 次/分钟/IP、登录/注册等匿名入口按 IP 和指纹单独限流、业务确认/提交 5 次/分钟/主体、客服读取 120 次/分钟/主体；不存在匿名消息配额。
- 生产数据库目标 `RPO <= 15 分钟`、`RTO <= 4 小时`，对象存储目标 `RPO <= 24 小时`、`RTO <= 8 小时`；季度执行恢复演练。当前本地 PostgreSQL 和文件持久化尚未完成这些恢复指标的验收。
- CI/CD 必须执行 Schema/类型/单元/契约/权限/迁移测试、依赖与密钥扫描、前端构建，并为制品记录 SHA 与 SBOM；数据库变更采用向前兼容迁移。

## 9. 验证要求与参考

身份矩阵至少覆盖：无令牌、跨用户、跨租户、跨队列、订单号枚举、附件交叉引用、被撤销的长连接、伪造绑定、CSRF、角色自报。事务测试覆盖：并发消息、运行取消/重试与发送竞争、旧 attempt 事件迟到、并发接管、重复确认、跨会话权益竞争、调用后崩溃、乱序回调及升级迁移。归档测试覆盖对象授权、脱敏、manifest/SHA 复算和只读回放不产生副作用。

当前后端已测试基础归属、CSRF、接管、幂等、附件隔离、真实进程重启与事件恢复；上述完整矩阵的多租户、权益竞争、外部回调、删除/备份和合同兼容仍待验收。

参考：[RFC 9457 Problem Details](https://www.rfc-editor.org/rfc/rfc9457.html)、[RFC 9700 OAuth 2.0 Security BCP](https://www.rfc-editor.org/rfc/rfc9700.html)、[AWS Transactional Outbox](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html)、[LangGraph Durable Execution](https://docs.langchain.com/oss/python/langgraph/durable-execution)。

## 10. 2026-10-16 当前实现核查

[全模块评估](../../验证与运行/系统全模块技术与架构评估报告-2026-10-16.md)确认 I04 外部调用早于命令校验、I05 买家 citations 含内部检索字段、I06 公开目录返回 private 文档元数据、I09 Knowledge 缺禁止自批约束、I11 状态字段宽松导致枚举漂移。工作台“我处理中”还缺归属投影（I07）。

本专项的身份、最小投影、命令先验证、独立审批与严格状态合同继续有效；生成检查通过仅证明代码与制品一致。修复按评估 W3/W4/W5 执行，加入缺头上游零调用、匿名/买家字段白名单、私有目录不可见、禁止自批、跨员工归属和非法枚举反例；不把本机单组织验证扩大为多租户或生产权限已通过。
