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

第一条命令校验 Excel、还原订单合并单元格并生成带 SHA 的私有 JSONL；第二条命令迁移数据库后导入 872 条买家可见 Q&A、由同批标题派生的 872 条 `query_examples`、1,042 条 PN 桥、16 个虚拟订单和 329 个经销商。3 条 `Consumer Invisible` 知识、63 条历史客诉和 10 个附件不会进入运行库。问题理解辅助只在产品已解析后检索同 PN Top-K，不包含答案正文或业务 Action。字段与边界见[赛事数据接入与系统适配](../docs/专项设计与开发指南/05-知识与数据/赛事数据接入与系统适配.md)。

比赛默认客服 RAG 到此为止，只使用上述 872 条可见赛事 Q&A。产品详情仍直接读取
官网产品档案、图片和资料目录，文章与手册链接可展示，但不会因此标记为已索引正文。

官网公开正文导入是后续离线评测或受控扩展能力，不属于比赛默认初始化：

```bash
make test-eufy-data
make import-official-knowledge
```

第二条命令会再次校验 `articles.ndjson`、`product_profiles.json`、manifest 及
`SHA256SUMS`，把 3,704 篇非空正文按产品 ID/PN、知识类型、发布时间和来源 SHA
写入 `documents/chunks`，并重建 published 向量索引。文档 ID 包含官网
`resource_id + source_sha256`；来源更新后旧版本转为 `archived`。官网内部及官网与
赛事 Q&A 之间的完全重复正文保留审计，但以 `duplicate_shadow` 排除回答检索。
只做数据库导入验证时可运行
`.venv/bin/python -m app.manage import-official-knowledge --skip-vector-sync`。

API 文档：`http://127.0.0.1:8000/docs`；健康与能力配置：`/api/health`。`capabilities.ai=true` 仅表示模型已配置，实际请求失败仍显示系统错误，不代表已完成云端验证。

## 账号与权限

访客首次访问获取限权 HttpOnly Cookie，可浏览公开支持内容，但不能创建、查看或操作业务服务；注册仅能创建买家。历史版本的访客记录在登录后需点击“绑定”才归入账户；Cookie 丢失或过期不能仅凭服务编号认领。登录有效期默认 14 天，尚未实现自动数据清理和找回密码。

工作人员通过交互式命令开通，没有内置密码：

```bash
.venv/bin/python -m app.manage create-staff --email YOUR_EMAIL --name YOUR_NAME
```

运行时角色枚举为 `visitor/buyer/seller`。当前为单组织原型：所有工作人员可查看队列、维护知识；写回复/备注/摘要/方案还需持有 10 分钟有效接管，支持续期、释放、转派。没有额外主管或运营身份。未实现多租户、分店铺/队列授权、OIDC、邮箱验证及独立审批权限。

所有受保护请求校验 Cookie；写请求额外校验 `X-CSRF-Token`。服务写操作使用 `Idempotency-Key`、事务锁与版本冲突检测；SSE 每轮重新校验登录和对象权限，支持 `Last-Event-ID`。内部备注和摘要不投影到买家。

## 模型与检索

在 `backend/.env` 配置后重启后端：

```dotenv
LLM_BASE_URL=https://ai-router-cn-pub.anker-in.com
LLM_API_KEY=
LLM_MODEL=hackathon/v_model/qwen-max
LLM_PROTOCOL=openai
LLM_PRIMARY_MODEL=
LLM_REVIEW_MODEL=hackathon/v_model/deepseek-v4-pro
LLM_CLASSIFY_MODEL=hackathon/v_model/deepseek-v4.1-flash
LLM_LONG_CONTEXT_MODEL=hackathon/v_model/kimi-k3
LLM_VISION_MODEL=hackathon/v_model/qwen-max
LLM_VIDEO_MODEL=hackathon/v_model/nova-pro
LLM_VISION=true
VIDEO_DIRECT_ENABLED=false
LLM_MAX_ATTEMPTS=3
LLM_RETRY_BASE_SECONDS=0.2
LLM_UNDERSTAND_MODEL=hackathon/v_model/nova-pro
LLM_UNDERSTAND_TIMEOUT=12
LLM_UNDERSTAND_MAX_ATTEMPTS=1
```

`LLM_MODEL` 仍是未配置角色时的默认模型，因此只配置旧变量的部署行为不变。角色模型只用于当前六类调用；`review/classify/long_context` 的输出是候选意见，不能决定退款、质保、责任或授权。接口同时支持 OpenAI `/chat/completions` 和 Anthropic `/messages`，后者携带固定版本 header；图片/视频只使用 base64 data URL。`VIDEO_DIRECT_ENABLED=false` 保留 FFmpeg 抽帧 + qwen-max 默认路径，Nova 直传只用于受控对比。

九模型能力、上下文和输出上限由 `app/model_registry.py` 维护。运行 Attempt 记录模型、协议、角色、usage 和延迟，不记录密钥或思维链。实网结果见[模型网关验证报告](../docs/验证与运行/主办方模型网关接入验证报告-2026-10-16.md)。

填入实际密钥和该账号可用的模型名。接口需支持 Chat Completions 的 JSON 输出；视觉模型另设 `LLM_VISION=true`。理解节点单独使用低延迟的 `LLM_UNDERSTAND_MODEL`，只调用一次；12 秒内超时或返回非法 Schema 时立即使用确定性意图、故障、情绪和安全规则继续本轮，不让 Provider 异常使整单失败。新前端图片和视频按 `Message.attachment_refs` 绑定本轮消息；缺引用且 `use_images=true` 的新请求，以及缺引用的旧视觉作业，仍可回退读取本服务最新两项视觉材料。首页使用“建单暂缓 -> 上传 -> 启动分析”，避免首轮先于附件执行。PDF 保存供人工查看。

视频由 `imageio-ffmpeg` 自带的 FFmpeg 校验，单段最长 60 秒，在 20 秒预算内按场景变化选择最多 6 帧，无明显变化时回退均匀抽帧；帧证据保留源附件、选择原因、帧序号和毫秒时间戳。开启 `VIDEO_AUDIO_ASR_ENABLED` 后提取 16 kHz 单声道音轨并送入已配置 ASR；`VIDEO_UNDERSTANDING_MODE=frames/direct/hybrid` 控制抽帧、Nova 直传或双路候选。模型可输出有时间范围的运动、状态变化、间歇故障和声画对应观察，但单帧不得推断隐藏机械原因。`config/part_manifests.json` 当前仍只是部件识别词表，不是官方 BOM。

### Agent 代码入口

从 [graph.py](app/agent/graph.py) 的 `execute_graph` 开始阅读。节点和条件边定义在 [workflow.py](app/agent/workflow.py)。

| 处理阶段 | 主要文件 |
| --- | --- |
| 加载历史消息、证据和附件 | [turn_context.py](app/agent/turn_context.py) |
| 理解用户输入、识别材料、规范化诉求 | [intake.py](app/agent/turn/intake.py)、[materials.py](app/agent/turn/materials.py)、[request.py](app/agent/turn/request.py) |
| 保存证据、校验任务依赖 | [persistence.py](app/agent/turn/persistence.py)、[task_graph.py](app/agent/task_graph.py) |
| 选择专家、更新黑板、判断是否继续 | [orchestration.py](app/agent/orchestration.py)、[planning.py](app/agent/planning.py) |
| 分发任务、执行专家子图、合并结果 | [execution.py](app/agent/execution.py)、[experts.py](app/agent/turn/experts.py) |
| 选择追问、生成回复 | [questions.py](app/agent/turn/questions.py)、[response.py](app/agent/turn/response.py) |

订单和知识专家可以并行执行，规则专家在结果汇总后按需执行。每轮最多追加一次独立的只读知识检索。所有节点共享 24 次执行检查点、8 次模型调用和 8 次工具调用的预算。

理解节点只读取同一服务、当前源消息之前最近 12 条公开消息（总计最多 6000 字且最新优先）、最多 5 个当前任务摘要和已确认事实，用于问候/致谢识别、指代消解及省略式补充续接。纯寒暄直接进入回复节点并保留当前动作卡，不重复调用专家；首个有效问题会替换“你好”等无意义服务标题。历史文本不能升级为订单、质保或资格事实。专业节点只收到授权的委派输入。

Worker 在独立线程/事件循环执行，避免同步数据库行锁阻塞 HTTP。作业、attempt、委派、证据、任务和逐节点完整图快照持久化；普通异常即时写入失败终态。重试复用原消息，并在会话、消息、Evidence/Graph 版本和状态 SHA 一致时，从理解后的安全边界 hydrate 图状态，同时清除旧 Attempt 的委派/结果临时引用；已完成工具结果按持久幂等键复用。取消、新消息、接管或租约变化都会阻止迟到结果外发。工作人员运行归档提供脱敏节点 recorded replay，但不会重新调用模型、工具或业务接口；更多中后段业务节点继续执行仍待补齐。

当前检索先按确认 PN 强过滤，再并行使用中文双字词/英文分词 BM25 与本地特征哈希向量余弦，按 RRF 融合后做确定性重排，并用独立 `support_bps` 阈值过滤不支持片段。特征哈希明确标记为 `local_feature_hashing_not_learned_embedding`，是可复现本地向量基线，不冒充学习型 Embedding 或语义模型；正式 Provider 不可用的状态也不会被隐藏。服务从产品页创建时只接受 `product_id`，后端解析 PN、档案 SHA 和来源页作为受控证据；任意客户端产品字符串被拒绝。知识发布前检查来源 SHA、适用条件及常见个人信息格式；这不是答案正确率评测，也不代表完整隐私扫描。

## 意图理解与产品消歧

`config/understanding_rules.json` 配置产品别名/型号变体/品类上下文、口语故障、
意图短语、地区和渠道路由；`UNDERSTANDING_RULES_PATH` 可切换文件。加载器按路径和
修改时间热更新，配置缺失、JSON/Schema 无效或键重复时失败关闭，不沿用旧版本。
同名 `S1 Pro` 当前覆盖 T2080 扫地机器人、T8D04 吸奶器和 T6010 洗瓶机；
候选分数是 `rank_score`，不是校准概率。

每个拆分诉求生成稳定 `request_item_id` 和独立 `RouteDecision`。订单未命中不等于
经销商订单；经销商授权不等于在保；地区缺失要求补充，地区未映射或经销商歧义转人工。
内部路由只在工作人员 `staff.service_context` 投影，买家详情不返回。

运行模块 3 工程回归：

```bash
.venv/bin/python scripts/evaluate_module3.py
```

当前夹具验证规则回归，不是生产金标。真实 95%/98%/<1% 指标必须在独立双人标注并仲裁的
冻结测试集上重新计算。

## ASR、TTS 与轻量数字人

消息朗读通过 `POST /api/v1/messages/{message_id}/speech-renders?segment={index}` 请求。后端重新校验当前身份对消息所属服务的读取权，只接受 `ai/human/system` 的已落库公开文本，并按配置确定性分句；客户端不能提交任意朗读正文。供应方临时 URL 会在服务端下载、验证为 WAV 并写入内容哈希缓存。浏览器通过 `GET /api/v1/speech-renders/{media_id}` 鉴权读取，不接触模型密钥或供应方 URL。

```dotenv
TTS_ENABLED=true
TTS_PROVIDER=dashscope_ws
TTS_API_URL=wss://maas.qianwenaiapi.com/api-ws/v1/inference
TTS_API_KEY=REPLACE_WITH_DEDICATED_TTS_KEY
TTS_MODEL=qwen-audio-3.0-tts-flash
TTS_VOICE=longanhuan_v3.6
TTS_RATE=0.92
TTS_PITCH=1.0
TTS_VOLUME=75
TTS_INSTRUCTION=
TTS_CACHE_DIR=var/speech
TTS_SEGMENT_CHARACTERS=90
TTS_ENROLLMENT_API_URL=https://dashscope.aliyuncs.com/api/v1/services/audio/tts/customization
```

`dashscope_ws` 使用 DashScope Python SDK 直连 WebSocket，只接受独立 `TTS_API_KEY`，
不会复用 `LLM_API_KEY`。旧主办方 HTTP 网关仍可使用 `dashscope_audio`，该兼容模式才允许
空 `TTS_API_KEY` 时复用 LLM Key。`TTS_VOICE` 必须是目标模型实际支持的音色。如业务空间
使用专属域名，合成和复刻地址必须属于同一地域；复刻音色的
`target_model` 必须与直连模式的 `TTS_MODEL` 完全相同。

先将 `frontend/public/digital-human/xiaoxu-welcome.mp3` 放到临时、受控的公网 HTTPS
地址，再执行一次性复刻命令：

```bash
cd backend
export TTS_API_KEY='replace-with-dashscope-key'
.venv/bin/python scripts/enroll_tts_voice.py \
  --sample-url 'https://your-controlled-host/xiaoxu-welcome.mp3' \
  --target-model qwen-audio-3.0-tts-flash \
  --prefix xiaoxu
unset TTS_API_KEY
```

上述复刻命令仅适用于百炼直连模式。命令成功时标准输出只有 `voice_id`；将它写入
`TTS_VOICE` 后重启后端。样本需为
3–30 秒、低噪声且已获得声音使用授权，临时公网文件在复刻完成后应删除。若从百炼直连切回
主办方网关，恢复 `dashscope_audio`、网关 URL 和带
`hackathon/v_model/` 前缀的模型名即可。

语音转写通过 `POST /api/v1/transcriptions` 请求，只接收不超过 10 MiB 的
WebM/WAV/MP4/OGG/MPEG 音频。接口只返回草稿，不直接创建消息。普通模式由用户确认后
调用原消息接口；只有用户显式开启的连续语音模式才由前端在 1.2 秒停说后自动提交。

```dotenv
ASR_ENABLED=true
ASR_API_URL=wss://dashscope.aliyuncs.com/api-ws/v1/realtime
ASR_API_KEY=REPLACE_WITH_DEDICATED_ASR_KEY
ASR_MODEL=qwen3-asr-flash-realtime
ASR_PROVIDER=dashscope_realtime
```

`dashscope_realtime` 将浏览器录音经 FFmpeg 解码为 16 kHz 单声道 PCM，通过
`session.update -> input_audio_buffer.append -> commit -> session.finish` 完成识别；该模式
要求独立 `ASR_API_KEY`。旧 HTTP 网关模式仍可复用服务端 `LLM_API_KEY`。
`capabilities.asr/speech=true`
只表示配置完整，不代表供应方实时健康。TTS 失败返回可判别的
`SPEECH_PROVIDER_UNAVAILABLE`；自动播报不会切换成不同的浏览器音色，只保留文字并提示，
用户手动点击朗读时才允许明确切换到本机朗读。播放器支持自动播报新公开回复、持久关闭、
暂停、继续、停止和路由切换清理。公开回复首句就绪即播放并预取下一句，响应中的规范分句
驱动数字人字幕和消息当前句高亮；回答结束后连续语音重新倾听。视频状态数字人覆盖待机、
倾听、思考、说话、安抚、完成及固定欢迎语。固定欢迎语使用同源音轨实现素材级唇形同步，
任意回复仅切换通用说话循环；当前不宣称 token 流式或音素级同步。

旧 HTTP ASR 不再把所有上传伪报为 WAV/16 kHz：WebM/WAV/MP4/OGG/MPEG 分别映射真实格式，
WAV 从 RIFF 头读取采样率，压缩格式不发送猜测采样率。2026-10-16 直连冒烟已用 TTS
生成有效 WAV，并由实时 ASR 准确回识同一句中文；该单样本只证明链路可用，不代表噪声、
并发、限流、时延或生产容量验收。

帮助文档、演示和宣传生图使用新增卖家接口 `/api/v1/content-images/generations`。
配置 `IMAGE_GENERATION_ENABLED/IMAGE_GENERATION_API_URL/IMAGE_GENERATION_API_KEY/
IMAGE_GENERATION_MODEL/GENERATED_CONTENT_DIR`；空生图密钥可复用 `LLM_API_KEY`。结果保存在独立目录，
固定标记 `non_evidence`，不得转为附件、证据或任何售后资格输入。

## 真实流程与边界

买家创建问题 → 产品消歧/结构化理解 → 官方知识或发布 SOP 单步反馈 → 授权订单行/物流与保修核验 → 补齐材料 → 核对方案 → 确认登记 → 人工审核与持续追踪。

新增 `/api/v1/services/{ref}/materials|step-feedback|order-grants|revoke-order-access|verify-purchase|confirmation-challenge|confirm-case|cancel-run|retry-run|resume-ai|case-review`，以及工作人员显式调用的 `/cases/{case_id}/submit|sync`；旧 `/api` 同等鉴权兼容。只给订单号不授予查询权；工作人员持接管租约、核验本服务凭证后签发一小时 grant。渠道授权与保修分别判定，未知值转人工。

补发需未送达且用户确认未收到；换货需有效发布 SOP 耗尽仍故障、在保和材料完整。退款政策缺失只登记待人工审核。方案保存不可变 SHA 和脱敏快照，一次性确认只存令牌摘要。确认重验版本、时效、资格和权益，在同一事务按模式创建 `SANDBOX-CASE-*` 或人工 `LOCAL-CASE-*`、操作与队列。重复请求不重复登记；停止 AI 不撤回已登记业务。

人工接管即停 AI，租约过期回人工队列；领取业务任务不自动取得回复权。默认 `CASE_INTEGRATION_MODE=sandbox`，工作人员可领取赛事业务单并显式推进 `accepted -> in_progress -> completed/rejected`；完成事件持久化 `provider_event_id + verified_at + sandbox_manifest_version`。配置外部 Adapter 后仍通过提交/同步接口核验供应方事件；`assisted` 只登记人工办理。赛事沙箱不标为生产受理或生产履约。运行库生产 SOP 仍须在 `/operations` 创建草稿并由另一名工作人员审核；`competition_sops.json` 只能通过两个不同工作人员身份显式 seed，且范围固定为赛事沙箱。

当前 `/api/v1` 提供 RFC 9457 Problem 和版本化 SSE `changed` 信封；详情全量消息、事件驱动快照重取。`make contracts` 生成合同，`make check` 检查漂移。本地特征哈希混合检索/RRF/确定性重排、普通/连续语音与视频抽帧已接入；学习型检索 Provider、媒体实网/精确口型，以及完整 `/sessions`、事件兼容、审批/加密地址、OIDC/队列权限、多端与生命周期待完成。当前差距见[文档基线](../docs/验证与运行/当前实现与验证基线.md)。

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

后端测试覆盖对象隔离、CSRF、幂等、接管/取消/租约、真实进程重启、事件续传，以及三类同名产品、规则热更新、口语故障、多需求拆分、渠道/地区路由、多轮上下文、同 PN 问句隔离、弱路由降级、SOP 反馈、规则边界、失效确认、来源变化、并发登记、退款人工和生成合同消费。可靠性专项还覆盖节点异常终态、安全恢复、ToolRun 重试/幂等、外部业务单完成证据、风险 Gate、规则包/SOP 双人审核和审计链防篡改。模型及外部 Provider 协议用本机 HTTP 服务器验证；未使用云端或供应方凭据，不计作真实质量与生产接入验收。

分项评测执行 `make evaluate-agent`，从私有 63 条工单生成历史分组清单、兼容标注模板、规则基线预测与报告，产物位于根目录 `var/evaluation/`，已设为 Git 忽略。当前不要求把这 63 条全量做成金银标或训练集，只保留为长文本、多诉求、物流、隐私和不串品回放/回归；无独立人工真值时质量指标保持 `null/blocked`。旧 `ticket-r12/ticket-r31` 批次均返回 `ProviderError`；2026-10-16 新网关批次已经取得文本、视觉、视频和生图真实 200，但不改写旧批次，也不代表正式质量通过。C01-C10 工程矩阵只证明冻结工程行为。完整证据见[比赛决胜闭环验收报告](../docs/验证与运行/比赛决胜闭环验收报告-2026-10-15.md)和[模型网关验证报告](../docs/验证与运行/主办方模型网关接入验证报告-2026-10-16.md)。

## 容器运行

仓库根目录创建 `.env`，将 `POSTGRES_PASSWORD` 设为自行生成的随机十六进制密码；模型配置也放在这个文件。Compose 读取根 `.env`，本机 uvicorn 读取 `backend/.env`，两者不要混淆。

```bash
docker compose up --build
docker compose exec backend python -m app.manage ingest
docker compose exec backend python -m app.manage create-staff --email YOUR_EMAIL --name YOUR_NAME
```

启动自动迁移数据库并导入官方目录；PDF 正文用第二条命令导入。入口 `http://127.0.0.1:5173`，数据库不暴露宿主端口。服务仅绑定本机。容器声明了 PostgreSQL 和附件/知识缓存持久卷；不要使用 `docker compose down -v` 保留数据。本次没有运行 Docker daemon，配置静态校验不等于镜像构建和容器验收。

本地备份需同时保留 PostgreSQL dump 与 `var/uploads`；仅备份数据库不能恢复附件。已有备份恢复、删除期限和生产 RPO/RTO 尚未验收。HTTPS 部署需设置 `COOKIE_SECURE=true` 并使用实际站点的 CORS 配置。
## 本地 MCP Server

启动本地 MCP 示例服务：

```powershell
docker compose --profile mcp up -d --build mcp-server
$env:MCP_SERVER_URL = "http://127.0.0.1:9100/mcp"
$env:MCP_SERVER_TOKEN = "local-dev-token"
$env:MCP_TOOL_IDS = "lookup_order"
```

服务提供 `tools/list` 和 `tools/call`，当前包含 `lookup_order` 与 `lookup_logistics` 两个开发工具。需要让某个注册工具走 MCP 时，在环境变量中设置 `MCP_TOOL_IDS`，多个工具用逗号分隔。这样不需要修改代码。

```python
ToolDefinition(
    "lookup_order",
    "Query order and line information",
    "read",
    ("order",),
    transport="mcp",
)
```

本地开发服务支持可选的 Bearer Token。设置 `MCP_SERVER_TOKEN` 后，网关和 MCP Server 必须使用同一个 Token。本地开发服务返回演示订单数据，不代表真实订单系统。Docker Compose 中后端容器应使用 `http://mcp-server:9100/mcp`，宿主机本地运行后端才使用 `http://127.0.0.1:9100/mcp`。接入真实服务时，只需要替换 `MCP_SERVER_URL`，并保持 `tools/call` 的 JSON-RPC 响应结构。
