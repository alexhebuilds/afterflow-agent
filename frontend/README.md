# TraceWeave AI Support 前端

Vue 3 + TypeScript + Vite + Pinia。工程包含两条隔离入口：

- `src/live/` 是调用真实 FastAPI 的服务工作区，不预填客户、订单、会话或成功回执。
- `src/prototype/` 是 `/prototype` 下无需后端的完整交互原型；产品与公开资料读取已校验的 eufy 官方快照，服务与订单仍使用明确标记的本地示例状态。

## 启动

检查完整 UI 原型只需从 `frontend/` 执行：

```bash
npm ci
npm run dev
```

打开 `http://127.0.0.1:5173/prototype`。运行真实 API 页面时，再按[后端说明](../backend/README.md)启动 PostgreSQL、迁移和 API；默认代理 `/api` 到 `http://127.0.0.1:8000`。端口占用时以终端输出为准。自定义启动：

```bash
API_PROXY_TARGET=http://127.0.0.1:8001 npm run dev -- --port 5175
```

| 路由 | 实际功能 |
| --- | --- |
| `/` | 描述新问题、查看已有服务；提交后打开详情 |
| `/support/services` | 本浏览器访客服务或登录买家本人的服务；筛选与检索 |
| `/support/services/:ref` | 进度/方案、沟通记录、附件，持续接收 SSE 变化 |
| `/support/search`、`/support/manuals` | 官方资料目录与已索引正文搜索，原文和页码可追溯 |
| `/support/products`、`/support/products/s1-pro` | S1 Pro / T2080 资料入口 |
| `/support/orders` | 如实说明订单与质保尚未接入，转服务或官方渠道 |
| `/support/contact` | 在同一服务中请求工作人员，或前往官方支持 |
| `/login` | 买家注册、买家/工作人员登录；访客记录明确绑定 |
| `/agent` | 工作人员队列、接管/续期/释放/转派、回复、备注、摘要和方案 |
| `/operations` | 同一工作人员身份下维护知识候选、检查/发布/回滚及真实统计 |
| `/support/service-status` | 跳转“我的服务” |
| `/buyer`、`/ai-support` | 跳转服务首页 |
| `/prototype` | 无后端完整 UI 原型：买家首页、产品、搜索、服务、订单、联系、账户和身份 |
| `/prototype/staff/*` | 原型工作人员工作台：服务处理、知识管理、产品档案和服务分析 |
| `/prototype/guide` | 原型页面索引、数据导出/重置与 Adapter 接入说明 |

买家页采用服务问题、进度和下一步组织信息，不使用历史聊天侧栏。主色 `#005F92`；支持桌面和手机布局。工作人员入口要求真实账号，前端隐藏按钮不能替代后端授权。

## 可复现主链

1. 首页描述问题，进入服务详情；未配置模型时明确显示 AI 不可用，可以查资料或请求人工。
2. 上传真实图片/PDF，补充情况；新建第二项服务后，第一项仍能从“我的服务”打开。
3. 买家注册/登录后点击绑定访客服务。另一个浏览器登录同一买家，可以恢复记录。
4. 在另一个浏览器上下文登录通过管理命令创建的工作人员，进入 `/agent` 接管该服务。
5. 维护已确认事实/已尝试步骤/承诺/下一步，发送回复和排障方案。买家页面通过 SSE 更新。
6. 买家确认方案，工作人员记录排障结果；买家确认问题解决后关闭并评价。
7. 外部寄修/退换方案只能保持待外部办理，不能伪造回执或标记维修完成；须完成或取消所有方案才可关闭服务。

附件真实保存并校验内容；每项服务最多 12 个、每个不超过 10 MB。视觉模型已配置时可以勾选图片理解。没有伪转写、视频邀请或播放动画冒充媒体接入。

## 工程与数据

`src/live/` 包含实际页面、API Store、类型和布局；`src/prototype/` 包含独立 Shell、页面、组件、只读 Catalog Store 和本地业务 Store；`public/catalog/` 保存 241 个产品、5,456 条资料索引及按哈希分片的文章正文。`src/router/` 负责两套入口及真实工作人员路由守卫；`src/shared/design-tokens.css` 保存共用视觉变量。`backend/app/contracts.py` 和 FastAPI `/openapi.json` 是真实入口的当前请求字段来源，TS 类型目前手工维护。

业务记录只保存在后端，未发送草稿只在当前页面内存中保留，刷新或切换详情会清空。页面切换取消旧订阅/请求，快照按版本拒绝倒退。API 写请求携带 CSRF 与幂等键；跨身份服务、材料和内部备注由后端隔离。SSE 事件作为变更通知触发快照重取。

`/prototype` 仅将角色、服务、订单示例、知识候选和个人资料保存在浏览器
`localStorage`；官方产品目录不持久化到浏览器存储。可从 `/prototype/guide` 导出或
恢复示例业务状态。刷新公开目录时在仓库根目录运行
`make build-eufy-frontend-catalog`。后续接入服务、业务与治理 API 时，应以 Adapter
替换 `src/prototype/store.ts` 和 `data.ts`，不能把本地原型身份或回执当作真实授权与
办理结果。

当前为单组织原型：全部工作人员可访问队列和知识；没有独立主管/运营身份，也没有更细的店铺与队列授权。列表与消息分页、摘要原文定位、完整审批/地址流程、分服务草稿持久化、原生端及正式 AI 效果评测仍待实现。

## 检查与测试

需要本机测试库 `traceweave_e2e`。数据库名必须以 `_e2e` 结尾，测试会清空该库；正式应用库不写入验收账号。

```bash
npx playwright install chromium
npm run typecheck
npm run build
npm test
```

Playwright 自动启动独立真实后端 `8002` 和 Vite `5176`，不复用用户正在操作的预览。`tests/e2e/workspace.spec.ts` 验证真实 API 主链；`tests/e2e/prototype.spec.ts` 验证 15 个原型路由、390/1440px 无溢出、首页 axe、显式建服务、资料阅读、人工接管、资料推送与方案确认。仅在测试库创建测试工作人员，不在真实运行时提供演示登录。

失败保留 trace/截图；首页截图在 `test-results/home-390.png` 和 `test-results/home-1440.png`。`_shots/` 中旧 v2 截图不代表当前实现。自动无障碍检查不能替代完整人工验收。

启动命令与外部依赖见[后端说明](../backend/README.md)；完整目标见[前端原型设计](../docs/专项设计与开发指南/前端原型设计.md)。当前实现不等于 Core Release / Full Target 全部完成。
