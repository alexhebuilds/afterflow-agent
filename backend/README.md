# TraceWeave 真实服务后端

FastAPI + PostgreSQL，默认运行时无 Mock、种子订单或演示账号。可显式导入赛事虚拟订单与经销商只读沙箱；数据库保存用户、登录凭据摘要、服务、消息、方案任务、附件元数据、事件、幂等记录、模型任务及知识索引，附件二进制保存在 `var/uploads`。

## 本地运行

需要 Python 3.12+ 和运行中的 PostgreSQL 16+。在仓库根目录执行 `make setup`，使用 PostgreSQL 的 `createdb traceweave` 建库。下列命令在 `backend/` 执行：

```bash
cp .env.example .env
.venv/bin/alembic upgrade head
.venv/bin/python -m app.manage ingest
.venv/bin/uvicorn app.main:app --reload
```

默认 `DATABASE_URL=postgresql+psycopg:///traceweave` 通过 Unix Socket 使用系统用户。远程数据库设置完整连接 URL。数据库账号必须有建表/迁移权限。不要对已有数据库重复执行 `createdb`。

`ingest` 导入仓库已核验的 S1 Pro T2080 官方目录，再下载中文 PDF，提取正文、页码和 SHA-256。网络慢时可先加 `--catalog-only`；目录链接可浏览，但未索引正文不能充当模型证据。缓存位于 `var/knowledge/s1-pro-zh.pdf`，重复入库会事务性替换该文档的切片，不删除用户服务。

赛事资料包是私有输入，不提交 Git。在仓库根目录运行：

```bash
make prepare-competition-data
make import-competition-data
```

第一条命令校验 Excel、还原订单合并单元格并生成带 SHA 的私有 JSONL；第二条命令迁移数据库后导入 872 条买家可见 Q&A、16 个虚拟订单和 329 个经销商。3 条 `Consumer Invisible` 知识、63 条历史客诉和 10 个附件不会进入运行库。字段与边界见[赛事数据接入与系统适配](../docs/专项设计与开发指南/05-知识与数据/赛事数据接入与系统适配.md)。

API 文档：`http://127.0.0.1:8000/docs`；健康与能力配置：`/api/health`。`capabilities.ai=true` 仅表示模型已配置，实际请求失败仍显示系统错误，不代表已完成云端验证。

## 账号与权限

访客首次访问获取 HttpOnly Cookie；注册仅能创建买家。访客记录在登录后需点击“绑定”才归入账户；Cookie 丢失或过期不能仅凭服务编号认领。登录有效期默认 14 天，尚未实现自动数据清理和找回密码。

工作人员通过交互式命令开通，没有内置密码：

```bash
.venv/bin/python -m app.manage create-staff --email YOUR_EMAIL --name YOUR_NAME
```

运行时角色枚举为 `visitor/buyer/seller`。当前为单组织原型：所有工作人员可查看队列、维护知识；写回复/备注/摘要/方案还需持有 10 分钟有效接管，支持续期、释放、转派。没有额外主管或运营身份。未实现多租户、分店铺/队列授权、OIDC、邮箱验证及独立审批权限。

所有受保护请求校验 Cookie；写请求额外校验 `X-CSRF-Token`。服务写操作使用 `Idempotency-Key`、事务锁与版本冲突检测；SSE 每轮重新校验登录和对象权限，支持 `Last-Event-ID`。内部备注和摘要不投影到买家。

## 模型与检索

在 `backend/.env` 配置后重启后端：

```dotenv
LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
LLM_API_KEY=
LLM_MODEL=
LLM_VISION=false
LLM_MAX_ATTEMPTS=3
LLM_RETRY_BASE_SECONDS=0.2
```

填入实际密钥和该账号可用的模型名。接口需支持 Chat Completions 的 JSON 输出；视觉模型另设 `LLM_VISION=true`，用户勾选图片理解才将最近两张已上传图片发送给模型。PDF 作为人工材料保存，不做自动图片识别。

`app/agent/graph.py` 实现 LangGraph 协调主图和订单、知识、规则专业子图。理解、专家计划/验证和回复采用严格 JSON Schema；独立订单/知识查询最多两路并行，共享 24 次转换、8 次模型和 8 次工具预算。理解节点只读取同一服务、当前源消息之前最近 12 条公开消息（总计最多 6000 字且最新优先）、最多 5 个当前任务摘要和已确认事实，用于问候/致谢识别、指代消解及省略式补充续接。纯寒暄直接进入回复节点并保留当前动作卡，不重复调用专家；首个有效问题会替换“你好”等无意义服务标题。历史文本不能升级为订单、质保或资格事实。专业节点只收到授权的委派输入。

Worker 在独立线程/事件循环执行，避免同步数据库行锁阻塞 HTTP。作业、attempt、委派、证据、任务和逐节点执行历史持久化；普通异常即时写入失败终态。重试复用原消息，并在 Evidence/Graph 版本一致时从理解后的安全边界恢复；已完成工具结果按持久幂等键复用。取消、新消息、接管或租约变化都会阻止迟到结果外发。当前不支持从任意 LangGraph 内部节点直接 hydrate。

当前检索为中文双字词 + 英文分词的 BM25 词法检索，没有向量检索或重排。服务可携带产品 PN/名称，检索据此排除其他产品资料；产品未提供时标记“待识别产品”，模型必须先澄清而不能默认 T2080。知识发布前检查来源 SHA、适用条件及常见个人信息格式；这不是答案正确率评测，也不代表完整隐私扫描。

## TTS 与轻量数字人

消息朗读通过 `POST /api/v1/messages/{message_id}/speech-renders` 请求。后端重新校验当前身份对消息所属服务的读取权，只接受 `ai/human/system` 的已落库公开文本；供应方临时 URL 会在服务端下载、验证为 WAV 并写入内容哈希缓存。浏览器通过 `GET /api/v1/speech-renders/{media_id}` 鉴权读取，不接触模型密钥或供应方 URL。

```dotenv
TTS_ENABLED=true
TTS_API_URL=https://ai-router-cn-pub.anker-in.com/openai_passthrough/services/audio/tts/SpeechSynthesizer
TTS_API_KEY=
TTS_MODEL=hackathon/v_model/qwen-audio-3.0-tts-flash
TTS_PROVIDER=dashscope_audio
TTS_VOICE=longanhuan_v3.6
TTS_CACHE_DIR=var/speech
```

`TTS_API_KEY` 为空时复用服务端 `LLM_API_KEY`。`capabilities.speech=true` 只表示配置完整，不代表供应方实时健康；上游失败返回可判别的 `SPEECH_PROVIDER_UNAVAILABLE`，前端明确切换到浏览器朗读。播放器支持暂停、继续、停止和路由切换清理；视频状态数字人覆盖待机、倾听、思考、说话、安抚、完成及固定欢迎语。固定欢迎语使用同源音轨实现素材级唇形同步，任意回复仅切换通用说话循环，不宣称音素级同步。ASR、视频理解和按消息动态生成数字人短片仍未实现。

## 真实流程与边界

买家创建问题 → 产品消歧/结构化理解 → 官方知识或发布 SOP 单步反馈 → 授权订单行/物流与保修核验 → 补齐材料 → 核对方案 → 确认登记 → 人工审核与持续追踪。

新增 `/api/v1/services/{ref}/materials|step-feedback|order-grants|revoke-order-access|verify-purchase|confirmation-challenge|confirm-case|cancel-run|retry-run|resume-ai|case-review`，以及工作人员显式调用的 `/cases/{case_id}/submit|sync`；旧 `/api` 同等鉴权兼容。只给订单号不授予查询权；工作人员持接管租约、核验本服务凭证后签发一小时 grant。渠道授权与保修分别判定，未知值转人工。

补发需未送达且用户确认未收到；换货需有效发布 SOP 耗尽仍故障、在保和材料完整。退款政策缺失时仅登记诉求待人工审核。方案保存不可变 SHA、脱敏地址/材料快照；买家点击确认时签发一次性令牌，只存摘要、不进入持久动作卡/SSE。确认校验版本、时效、资格和权益去重，在同一事务创建 `LOCAL-CASE-*`、操作账本及人工队列。重复请求不重复登记；停止 AI 不撤回已登记业务。

人工接管即停 AI，租约过期回人工队列；领取业务任务不自动取得回复权。工作人员可领取、补材料、拒绝、释放，并在配置外部 Adapter 后显式提交或同步业务单。首次建单不能直接标记完成；只有供应方返回 `provider_event_id + verified_at` 的完成事件才可完成任务。未配置供应方时保持 assisted，不标为生产受理或完成。全部任务、业务单、未知操作和交接闭合后才能关闭与评价。运行库真实重点 SOP 须在 `/operations` 创建草稿，再由另一名工作人员审核；旧的未审核 SOP 会由迁移退回草稿，工程测试 SOP 不自动导入业务库。

当前 `/api/v1` 提供 RFC 9457 Problem 和版本化 SSE `changed` 信封；详情仍全量消息，事件驱动快照重取。`make contracts` 生成 OpenAPI、Schema、Python/TS 类型，`make check` 检查漂移。完整 `/sessions`、角色映射、逐事件兼容、独立审批/加密地址、OIDC/队列权限、向量检索/重排、媒体、多端与数据生命周期仍待完成。

## 工具、门控与外部 Adapter

所有 Agent 工具经统一网关执行，保存 `ToolRun`、截止时间、分类重试、指数退避、熔断、脱敏输入摘要和强类型输出。规则、风险门控及关键证据变更分别保存 `RuleRun`、`GateDecision` 与服务级 `DecisionEvent` SHA-256 哈希链。买家投影不显示置信度、工具名、规则 ID 或审计；工作人员只看到脱敏摘要。

```dotenv
ORDER_INTEGRATION_MODE=sandbox
ORDER_API_BASE_URL=
ORDER_API_TOKEN=
CASE_API_BASE_URL=
CASE_API_TOKEN=
TOOL_TIMEOUT=10
TOOL_MAX_ATTEMPTS=3
TOOL_RETRY_BASE_SECONDS=0.1
TOOL_CIRCUIT_FAILURE_THRESHOLD=5
TOOL_CIRCUIT_WINDOW_SECONDS=60
GATE_INFORMATIONAL_THRESHOLD_BPS=7000
GATE_GUIDANCE_THRESHOLD_BPS=8500
GATE_TRANSACTIONAL_THRESHOLD_BPS=9000
GATE_CALIBRATION_VERSION=evidence-reliability.v1
```

订单模式只允许 `sandbox/external/disabled`。外部订单使用 `GET /orders/{order_ref}`；业务单使用 `POST /cases` 与 `GET /cases/{external_case_ref}`。精确请求、响应、幂等和验收门禁见[外部 Provider 合同](../docs/contracts/external-provider-contracts.md)。没有供应方地址、Token、网络白名单和沙箱证据时，Adapter 代码不等于生产接入。

## 检查与测试

创建 `traceweave_test` 和 `traceweave_e2e` 后，在仓库根目录执行：

```bash
make check
make test
```

`TEST_DATABASE_URL` 与 `E2E_DATABASE_URL` 可分别覆盖连接，数据库名必须以 `_test` / `_e2e` 结尾。测试会清空对应测试数据库，绝不能指向业务库。应用库不自动写入测试账号或服务。

后端测试覆盖对象隔离、CSRF、幂等、接管/取消/租约、真实进程重启、事件续传，以及同名产品、多轮上下文、SOP 反馈、规则边界、失效确认、来源变化、并发登记、退款人工和生成合同消费。可靠性专项还覆盖节点异常终态、安全恢复、ToolRun 重试/幂等、外部业务单完成证据、风险 Gate、规则包/SOP 双人审核和审计链防篡改。模型及外部 Provider 协议用本机 HTTP 服务器验证；未使用云端或供应方凭据，不计作真实质量与生产接入验收。

分项评测执行 `make evaluate-agent`，从私有 63 条工单生成分组清单、标注模板、规则基线预测与报告，产物位于根目录 `var/evaluation/`，已设为 Git 忽略。分组关联订单、附件和重复文本；当前划分为 39 条开发、10 条校准、14 条测试。没有双人复核和仲裁细标签时，金标分母为 0、准确率为 `null`；模型模式无配置时明确 `blocked`。基线可运行不等于质量达标，NSS 不可计算。完整目标及本次验证记录见[验收手册第 20 节](../docs/验证与运行/验收场景与运行手册.md#20-当前可执行范围)。

## 容器运行

仓库根目录创建 `.env`，将 `POSTGRES_PASSWORD` 设为自行生成的随机十六进制密码；模型配置也放在这个文件。Compose 读取根 `.env`，本机 uvicorn 读取 `backend/.env`，两者不要混淆。

```bash
docker compose up --build
docker compose exec backend python -m app.manage ingest
docker compose exec backend python -m app.manage create-staff --email YOUR_EMAIL --name YOUR_NAME
```

启动自动迁移数据库并导入官方目录；PDF 正文用第二条命令导入。入口 `http://127.0.0.1:5173`，数据库不暴露宿主端口。服务仅绑定本机。容器声明了 PostgreSQL 和附件/知识缓存持久卷；不要使用 `docker compose down -v` 保留数据。本次没有运行 Docker daemon，配置静态校验不等于镜像构建和容器验收。

本地备份需同时保留 PostgreSQL dump 与 `var/uploads`；仅备份数据库不能恢复附件。已有备份恢复、删除期限和生产 RPO/RTO 尚未验收。HTTPS 部署需设置 `COOKIE_SECURE=true` 并使用实际站点的 CORS 配置。
