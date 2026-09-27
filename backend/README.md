# TraceWeave 真实服务后端

FastAPI + PostgreSQL，运行时无 Mock、种子订单或演示账号。数据库保存用户、登录凭据摘要、服务、消息、方案任务、附件元数据、事件、幂等记录、模型任务及知识索引；附件二进制保存在 `var/uploads`。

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
```

填入实际密钥和该账号可用的模型名。接口需支持 Chat Completions 的 JSON 输出；视觉模型另设 `LLM_VISION=true`，用户勾选图片理解才将最近两张已上传图片发送给模型。PDF 作为人工材料保存，不做自动图片识别。

模型请求使用最近 8 条沟通记录、工作人员摘要和检索片段。后台任务持久化并带租约；进程重启后恢复未完成任务；新消息、人工接管、关闭或任务被重新领取后，过期结果不得写入。模型只能生成建议，不能执行业务动作。引用必须来自本次检索集合。

当前检索为中文双字词 + 英文分词的 BM25 词法检索，没有向量检索或重排。知识发布前检查来源 SHA、适用条件及常见个人信息格式；这不是答案正确率评测，也不代表完整隐私扫描。

## 真实流程与边界

买家创建问题 → 上传材料/补充消息 → 请求工作人员 → 工作人员接管、回复、维护摘要、提出不可变方案 → 买家确认 → 排障任务由工作人员记录结果 → 买家关闭和评价。

寄修、退换和质保等方案确认后保持 `waiting_external`；外部系统未接入，后端拒绝将其办结，不生成外部工单号或回执。订单/视频集成接口返回 `503 INTEGRATION_NOT_CONFIGURED`。前端提供浏览器原生朗读和停止；云端 ASR/TTS、实时视频、LangGraph SOP、L3 外部适配、结构化视觉提取、原生端壳和数据生命周期任务尚待实现。

当前详情读取全部消息，服务列表未分页；SSE 使用持久变更通知触发快照重取，尚非目标 `/api/v1` 的版本化事件合同。方案没有独立审批/地址快照，不能用于实际资金或权益动作。

## 检查与测试

创建 `traceweave_test` 和 `traceweave_e2e` 后，在仓库根目录执行：

```bash
make check
make test
```

`TEST_DATABASE_URL` 与 `E2E_DATABASE_URL` 可分别覆盖连接，数据库名必须以 `_test` / `_e2e` 结尾。测试会清空对应测试数据库，绝不能指向业务库。应用库不自动写入测试账号或服务。

后端测试覆盖对象隔离、CSRF、幂等、接管冲突/租约、不可伪造外部完成、附件校验/下载、正文检索、知识发布/回滚、真实进程重启及事件续传。模型协议用本机 HTTP 测试服务器验证请求/引用/晚到响应；未使用真实云端凭据，不计作提供商效果验收。

2026-09-27 验证：16 项 pytest、4 项 Playwright 通过；Ruff、Alembic 模型/迁移漂移检查、TypeScript 和生产构建通过。业务库没有测试用户或测试服务；只有官方目录与正文索引。

## 容器运行

仓库根目录创建 `.env`，将 `POSTGRES_PASSWORD` 设为自行生成的随机十六进制密码；模型配置也放在这个文件。Compose 读取根 `.env`，本机 uvicorn 读取 `backend/.env`，两者不要混淆。

```bash
docker compose up --build
docker compose exec backend python -m app.manage ingest
docker compose exec backend python -m app.manage create-staff --email YOUR_EMAIL --name YOUR_NAME
```

启动自动迁移数据库并导入官方目录；PDF 正文用第二条命令导入。入口 `http://127.0.0.1:5173`，数据库不暴露宿主端口。服务仅绑定本机。容器声明了 PostgreSQL 和附件/知识缓存持久卷；不要使用 `docker compose down -v` 保留数据。本次没有运行 Docker daemon，配置静态校验不等于镜像构建和容器验收。

本地备份需同时保留 PostgreSQL dump 与 `var/uploads`；仅备份数据库不能恢复附件。已有备份恢复、删除期限和生产 RPO/RTO 尚未验收。HTTPS 部署需设置 `COOKIE_SECURE=true` 并使用实际站点的 CORS 配置。
