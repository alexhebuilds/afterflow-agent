# TraceWeave AI Support 前端

Vue 3 + TypeScript + Vite + Pinia。`frontend/` 是唯一业务前端，所有页面使用真实
FastAPI、PostgreSQL、SSE、Cookie/CSRF 和幂等写入，不再保留独立静态原型。

## 启动

```bash
cd frontend
npm ci
npm run dev
```

默认地址为 `http://127.0.0.1:5173`，`/api/v1` 代理到
`http://127.0.0.1:8000`。修改后端地址：

```bash
API_PROXY_TARGET=http://127.0.0.1:8001 npm run dev -- --port 5175
```

浏览器侧 API 前缀可通过 `VITE_API_BASE` 覆盖，默认 `/api/v1`。

## 正式路由

| 路由 | 功能 |
| --- | --- |
| `/` | 创建真实服务，查看最近服务 |
| `/support/services` | 本身份可访问的服务列表与筛选 |
| `/support/services/:ref` | 对话、附件、排障、核验、登记、人工接力与进度 |
| `/support/products/t2080` | S1 Pro / T2080 产品支持 |
| `/support/search`、`/support/manuals` | 官方资料与说明书正文检索 |
| `/support/orders` | 在服务内发起订单归属、渠道和质保核验 |
| `/support/contact` | 继续已有服务或发起新服务 |
| `/login` | 买家注册/登录及工作人员登录 |
| `/agent` | 工作人员三栏工作台 |
| `/operations` | 知识治理、SOP 发布和真实服务统计 |

`/buyer`、`/ai-support` 保留为首页兼容跳转；旧 `/prototype/*` 不再存在。
工作人员路由由前端守卫和后端授权共同保护。

## 界面结构

- 买家首页沿用已确认原型的信息层级：问题入口、未完成服务、四项快捷办理和产品资料区。
- 桌面导航直接进入开始服务、我的服务、S1 Pro 支持和资料搜索；390px 使用四项固定底部导航。
- 服务详情采用对话主区与买家可见上下文双栏；移动端优先显示对话、当前动作和固定回复入口。
- `/agent` 在桌面使用队列、服务线程、证据与处理摘要三栏，并在单个视口内分别滚动。

## 已接业务

- 服务创建、列表、详情、消息、评分和多服务隔离。
- JPG、PNG、WebP、PDF、MP4、WebM 材料上传与授权下载。
- SSE 实时刷新、断线状态、快照版本防倒退和并发冲突重试。
- 单步排障、反馈、停止/重试、产品和材料更正。
- 订单用途授权、渠道购买与保修核验、授权撤回。
- 补发/换货/退款材料确认、本地登记和人工审核；不会伪装成外部履约完成。
- 人工接管、续期、释放、转派、公开回复、内部备注和处理摘要。
- 知识候选审核、来源/隐私检查、发布/撤回，以及有来源的 SOP 发布。

当前业务范围固定为 `eufy S1 Pro / T2080 / RoboVac`。真人视频客服和教程视频
模块已移除；故障短片仅作为附件保存，不会冒充视频分析。消息朗读使用浏览器
Speech Synthesis，失败不阻塞文字服务。

## 验证

需要本机隔离测试库 `traceweave_e2e`：

```bash
npm run typecheck
npm run build
npm test
```

Playwright 自动启动后端 `8002` 和前端 `5176`，覆盖真实 API 主链、工作人员接管、
订单核验与人工登记、知识/SOP、390px/1440px 响应式、无障碍和控制台错误。

原 Pixso 画板的分类、SHA-256 与迁移结论保存在
[`../docs/归档/前端画板审计/`](../docs/归档/前端画板审计/)，不再参与构建。
