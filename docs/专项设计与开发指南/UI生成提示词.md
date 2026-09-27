# 迹序 TraceWeave UI 生成提示词

> 版本：v3.2  
> 状态：Active  
> 最后更新：2026-09-27  
> 文档层级：L2 派生设计输入  
> 上游：[产品视角](./产品视角-角色与页面体系.md)、[前端原型设计](./前端原型设计.md)、[系统总体设计](../范围与总体设计/系统总体设计.md)、[任务模块](../范围与总体设计/任务模块.md)  
> 下游：GPT 内 UI/前端生成插件与 Vue 3 前端实现  
> 导航：[文档中心](../README.md)
>
> 文档职责：将当前产品边界转化为可直接交给 GPT 内 UI/前端生成插件的提示词。本文不重新定义产品范围；与上游冲突时以上游文档为准。
>
> 服务导向页面、三类身份与统一卖家工作台已连接真实后端。禁止恢复运行时 Mock/fixture 或岗位切换器；未来迭代必须调用实际 API。外部系统未接入时显示不可用，测试数据只写入隔离测试库。当前差距见前端工程说明。

## 0. 本次产品形态变化

旧版“官网首页 + 独立 AI Support 应用”的双层结构已废弃。当前产品只有一个统一的 **迹序 TraceWeave AI Support**：

```text
迹序 TraceWeave AI Support
├── /                         服务首页：描述新问题 / 继续已有服务
├── /support/services         我的服务
├── /support/services/:service_ref  服务详情：进度、沟通、资料
├── /support/*                同一产品内的自助服务模块
└── 卖家工作台（同一身份与导航）
    ├── /agent                服务处理与售后待办
    └── /operations           知识管理与数据分析
```

关键变化：

1. `/` 是买家开始或继续服务的入口：首次可直接描述问题，回访优先展示待办与进度。
2. 搜索、产品资料、说明书、订单/质保、服务进度和联系支持位于 `/support/*`，由 AI 会话串联，并把结构化结果带回同一会话。
3. `/ai-support` 与 `/buyer` 只做兼容跳转，不生成独立页面。
4. 产品品牌统一为 **迹序 TraceWeave AI Support**；eufy 是被服务的产品品牌，不是这套应用的 UI 品牌名称。
5. 当前唯一业务对象为 **eufy S1 Pro / T2080 / RoboVac**。
6. 会话允许多个诉求；每个诉求必须显示为独立、持久的 `service_task`，不能只展示一条聊天结果。
7. 自动结果、人工交接、审批、业务单和会话关闭是独立状态，不能合并成一条“已完成”。
8. 业务顺序固定为：方案生成 → 必要审批 → 买家确认 → 已登记 → 实际提交 → 已受理 → 履约 → 完成条件核验。
9. 客服工作台新增人工任务租约、首响/解决 SLA、转派、升级和结构化办结。
10. 真人实时视频是人工接管后的可选媒体层；默认不录制，失败时回到同一文本会话。
11. 保存对话，但不建设独立“历史会话”页。我的服务用问题标题组织，详情先看当前进度和下一步，再查看沟通记录。
12. 一项服务当前关联一个会话，可有多个任务/业务单；发起新问题不得清空旧服务。消息记录、Agent State 和本轮模型上下文分别管理。
13. 身份仅有访客、买家、卖家（工作人员）。审批、复核、知识治理和分析是工作人员的功能，不再设主管、审批者、运营或知识负责人等产品角色。

---

## 1. GPT 插件使用方式

1. 不向插件提供 `ui-landing.html`、`ui-prototype.html`、`ui-consumer.html` 的截图、代码或 DOM；它们是旧产品形态，只能作为反例。
2. 在 GPT 中新建一个专门的 UI 生成对话，先上传本文件；如果插件支持项目文件，再上传 `frontend/package.json`、`frontend/src/router/index.ts` 和相关页面组件。
3. 第一条消息发送“全局母提示词”，锁定产品、技术栈、数据边界和视觉方向。
4. 第二条消息发送“工程初始化提示词”，要求插件沿用实际 Vue 3 项目、Design Tokens、组件和 API 类型。
5. 后续每轮只追加一个页面提示词：买家端、自助服务、卖家服务处理或知识与分析。禁止一轮同时生成全站，以免插件丢失状态约束。
6. 每轮要求插件直接修改/生成代码并提供可预览页面；不要只输出设计说明、线框说明、截图或伪代码。
7. 如果插件默认生成 React/Next.js，明确拒绝并要求使用 Vue 3 Composition API + TypeScript strict；不要接受静默换栈。
8. 如果插件只能输出 HTML，要求生成单文件可运行交互原型，之后再迁移到 Vue；不得声称已经完成 Vue 集成。
9. 每轮结束要求插件自检：路由、响应式、交互、状态变体、无障碍、控制台错误和构建结果。
10. 所有页面提示词末尾追加“通用负向提示词”。

### 推荐对话顺序

```text
第 1 轮：全局母提示词
第 2 轮：工程初始化与共享设计系统
第 3 轮：/ 服务首页、我的服务与服务详情
第 4 轮：/support/* 自助服务
第 5 轮：/agent 卖家工作台的服务处理
第 6 轮：/operations 同一卖家工作台的知识与分析
第 7 轮：端到端实现与状态回归
第 8 轮：构建、响应式、无障碍和错误修复
```

---

## 2. 全局母提示词

```text
你是一名资深 AI Native 服务产品设计师、复杂售后业务设计师和企业客服工作台设计师。请为“迹序 TraceWeave AI Support”设计一套生产级 UI。

【一、产品不是多个站点，而是一个统一服务产品】

产品结构：
- /：服务首页。首次可直接描述问题，回访优先继续已有服务。
- /support/services：我的服务，按需要我处理、处理中、已结束组织。
- /support/services/:service_ref：服务详情，默认进度与下一步，含沟通记录和相关资料。
- /support/search：支持内容搜索。
- /support/products：产品支持目录。
- /support/products/:product_id：产品详情与资料。
- /support/manuals：说明书与支持文章。
- /support/orders：订单归属验证与质保入口。
- /support/service-status：兼容跳转到 /support/services，不生成第二套进度列表。
- /support/contact：联系支持。
- /agent：卖家（工作人员）工作台的服务处理模块，使用三栏布局。
- /operations：同一卖家工作台的知识管理与数据分析模块。
- /ai-support、/buyer：只跳转到 /，不要设计独立页面。

买家使用“开始服务 / 我的服务 / 帮助资料”三个导航。服务详情和 /support/* 共享应用壳、当前服务与任务。自助模块完成后回到原服务的当前动作，不跳回空白首页。不生成 ChatGPT 式历史聊天侧栏，不把服务进度藏在聊天或手机任务抽屉中。

卖家工作台使用“服务处理 / 知识管理 / 数据分析”导航，前者对应 /agent，后两项在 /operations 内切换。两条路径共用工作人员登录身份和工作台壳，不新增 /seller、岗位入口或权限管理页面。

【二、唯一业务对象】

- 被服务品牌：eufy
- 产品：S1 Pro
- 型号：T2080
- 品类：RoboVac
- 不得生成吸奶器，不得生成其他产品或全品类商城。
- 优先以产品名称、型号和功能图标表达身份，不生成占位图片，不臆造 S1 Pro 的精确外观。需要网页图片资源时统一使用 https://copilot-cn.bytedance.net/api/ide/v1/text_to_image?prompt={URL编码的具体真实场景描述}&image_size={允许尺寸}；允许尺寸为 square_hd、square、portrait_4_3、portrait_16_9、landscape_4_3、landscape_16_9，生成图片不得声称为官方实物证据。
- E03 等错误码只作为脱敏测试夹具，不在生产界面声称其官方含义。

【三、核心产品表达】

使用 TraceWeave Loop 解释能力，但不要把它做成持续占据主界面的技术流程图：
观察 → 固证 → 诊断 → 编排 → 校验。

面向买家转译为：
看懂问题 → 确认证据 → 给出当前一步 → 办理或转人工 → 验证结果。

面向客服显示可审计事实、规则与任务，不显示模型思维链。

【四、视觉方向】

关键词：精密、克制、可信赖、安静、高效、消费电子服务、专业工具。

设计变量：
- 页面背景 #F5F6F7
- 内容背景 #FFFFFF
- 主文字 #202124
- 次文字 #5F6368
- 边框 #E4E6E8
- 主操作蓝 #005F92
- 成功 #16794B
- 警告 #9A5B00
- 错误/阻断 #B42318
- 信息/等待 #326B88
- 字体 Source Sans 3 + Noto Sans SC
- 数字与时间使用 tabular numerals
- 4px 基础间距、8px 主间距
- 卡片圆角不超过 8px
- 阴影仅用于抽屉、Dialog、菜单和粘性区域
- 使用 Lucide 图标
- 状态同时使用文字、图标和颜色

禁止：紫色渐变、深色霓虹、赛博朋克、玻璃拟态、发光边框、漂浮 AI 球、机器人插画、营销 Hero、卡片墙、卡片套卡片、夸张 AI 动画。

【五、角色与数据边界】

仅有三类身份：
- 访客 guest：可浏览资料、开始咨询和排障，只访问本设备有效凭据对应的服务。
- 买家 buyer：查看本人账户服务与沟通记录，验证订单、确认售后方案、跟踪进度。
- 卖家（工作人员）staff：在授权店铺/队列范围内处理会话与售后、审批复核、管理知识、查看分析。

不新增主管、审批者、审核员、发布员或运营等身份。工作人员在同一身份下使用获授权功能；回复仍需有效接管，审批不代替买家确认，知识发布仍需经过审核与评测。不要在产品中放岗位切换器，买家导航也不展示工作台模块。文中“客服”只是工作人员的会话处理工作。购买凭证的 seller 商家名称不能授予 staff 权限。

买家端禁止显示：
- 模型名称、Prompt、Token、Agent 节点、工具名、内部重试。
- 情绪分数、紧急度分值、置信度数字、检索分数、匹配分数、规则 ID。
- 审计日志、客服内部备注、模型思维链。
- 未脱敏订单、地址和附件。
- 未经外部事实确认的业务完成状态。

卖家工作台的服务处理模块允许显示：
- 脱敏证据及 confirmed / missing / conflict / inferred 状态。
- 知识来源、规则结果、工具结果、任务、审批、业务单和审计摘要。
- 不显示模型思维链、密钥或未脱敏原文。

卖家工作台的知识与分析模块：
- 使用紧凑表格、筛选、批量操作和右侧详情抽屉。
- 外部基线、设计目标、实测结果必须明确标识。
- 没有数据时显示“暂无实测数据”，不生成虚构指标。
- 使用同一工作人员身份；查看来源会话或附件时仍校验对象范围，指标接口不附带私人正文。

【六、状态模型必须正确】

四个独立状态轴：
1. automation_outcome：null / resolved / case_submitted / seller_referred / escalated
2. handoff_status：none / requested / queued / accepted / released / cancelled
3. case_status：none / draft / awaiting_approval / awaiting_user_confirmation / recorded / human_reviewing / submitting / accepted / in_progress / completed / rejected / cancelled / manual_review
4. conversation_status：open / waiting_user / waiting_human / waiting_external / closed

审批独立：
approval_status = not_required / pending / approved / rejected / expired

必须正确表达：
- 等待审批不等于等待买家确认。
- 人工接管不等于审批通过。
- recorded 只表示本系统已登记。
- accepted 表示上游已受理。
- completed 只在完成条件被外部证据核验后显示。
- 一个会话可有多个 service_task 和多个 case；一项完成不能隐藏其他未完成项。
- 所有任务、业务单、外部结果和人工交接闭合后，conversation 才能 closed 并邀请最终满意度。
- 买家只看后端投影的自然语言状态和下一步，不把所有状态轴并列成主界面标签。
- 服务列表无需等待业务单生成；新问题创建独立服务并保留旧服务。service_ref 是导航引用，访问仍需授权，不是外部工单号。
- 消息记录保存沟通过程，State 保存当前处理进度，通过 session_id 关联；模型每轮使用当前结构化状态、近期消息与必要摘要，不重放全部历史。

【七、地址与隐私】

- 买家只看到脱敏地址摘要，例如“杭州市西湖区 · 李** · 188****1196”。
- 选择地址使用 address_ref + version；不要将完整地址直接放进会话卡片。
- 地址变化会使旧方案失效，页面需要提示重新生成方案、重新审批和重新确认。
- 订单号只启动归属验证；未授权时不能泄漏订单是否存在。

【八、人工队列与 SLA】

客服人工任务必须体现：
- assignee
- lease_expires_at
- 首响 SLA
- 解决 SLA
- escalation_level
- 待接管 / 已领取 / 即将到期 / 已超时 / 转派中 / 无值班人

租约或 SLA 超时不能静默交回 AI。自由备注、发送消息或释放接管不能自动完成 service_task；人工办结必须通过结构化表单提交原因、摘要和证据。

【九、媒体能力】

- TTS 默认关闭，可停止。
- ASR 转写进入输入框，用户编辑确认后发送。
- 视频附件显示上传、分析和时间点证据状态；低置信时补拍或人工查看。
- 数字人只播放最终可见文本，不参与业务判断。
- 真人实时视频仅在人工已接管、用户明确同意、短时媒体凭据有效时开放；默认不录制。
- 视频失败、权限拒绝、弱网或客服离线时回到同一文本会话，不丢失证据、任务或业务状态。

【十、环境与实现状态】

- Sandbox / Assisted / Live 只在应用外壳顶部显示一次。
- Sandbox 不能冒充真实安克系统接入。
- 不生成 TKT-* 等伪外部编号；本地演示编号使用 LOCAL-CASE-*，并写明“本系统已登记，等待人工确认”。
- Future 天猫、京东、抖音渠道尚未启用，当前界面不显示伪造渠道会话。

【十一、状态覆盖】

每个域必须提供：
loading、empty、error、offline、reconnecting、permission denied、session expired、conflict、manual review、等待用户、等待人工、等待外部系统、重复提交防护、草稿过期、数据未发放。

异步提交期间按钮尺寸稳定且不可重复点击；失败保留输入、附件和当前上下文；SSE 重连不重复发送消息。

【十二、响应式与无障碍】

- 买家端输出 390px、1024px、1440px。
- 卖家工作台各模块输出 1024px、1440px；390px 只提供受限查看和“请使用更大屏幕处理”。
- 移动端触控目标至少 44×44px，适配底部安全区。
- 提供键盘操作、明显 focus-visible、语义标题、aria-label、屏幕阅读器状态和 reduced-motion。
- 不依赖 hover 才能读取核心信息。

【十三、输出与执行方式】

你不是只提供设计建议，而是要直接生成可运行的前端产物。

技术栈硬约束：
- Vue 3 Composition API
- TypeScript strict
- Vite
- Vue Router
- Pinia
- Tailwind CSS
- Lucide Vue
- 不使用 React、Next.js、Svelte 或纯静态截图替代

工程输出：
- 先读取现有仓库结构，优先修改已有 `frontend/`，不要另建无关项目。
- 按 buyer、support、agent、operations 划分 feature。
- 用户仅有访客/买家/工作人员；当前 API 枚举 visitor / buyer / seller，对应目标合同 guest / buyer / staff。agent、operations 是模块名。权限使用后端实际投影。
- 沿用 `design-tokens`、共享 UI、领域类型、API Client 和路由。
- 使用实际 API 驱动状态，不在组件内复制规则或生成业务成功数据。
- 页面必须可运行；按钮、表单、Tabs、抽屉、Dialog、筛选、重试、上传模拟、路由跳转和响应式布局均可交互。
- 每个关键状态提供可切换的演示入口或开发态场景选择器，但不能让这些调试控件进入生产 UI。
- 运行 lint、type-check、build 和基础交互测试；修复全部阻断错误。
- 最终列出改动文件、启动命令、已验证页面和真实尚未接入的能力。

如果当前插件无法修改项目文件：
- 输出完整文件内容与明确路径，不只输出代码片段。
- 说明哪些文件为新增、哪些为替换。
- 不得声称已在仓库中完成实现。
```

---

## 3. GPT 插件工程初始化提示词

```text
请直接在现有 frontend/ 中初始化新版 TraceWeave UI 工程骨架，不要只输出线框或设计说明。

先完成以下工作：
1. 读取 package.json、router、现有 views/components/stores/types/style 文件，说明可以复用和需要替换的部分。
2. 保留 Vue 3 + TypeScript strict + Vite + Vue Router + Pinia + Tailwind CSS；缺少 Lucide Vue 时再安装。
3. 建立路由：/、/support/services、/support/services/:service_ref、/support/search、/support/products、/support/products/:product_id、/support/manuals、/support/orders、/support/contact、/agent、/operations；/support/service-status 重定向到 /support/services，/ai-support 和 /buyer 重定向到 /。
4. 沿用现有 src/live 和 shared 结构，按需要拆分组件；不得恢复 fixtures 运行层。
5. 建立买家与卖家工作台各自的导航，身份仅 guest/buyer/staff；/agent 与 /operations 共用卖家壳，不使用旧岗位选择器。买家提供 Service List、Service Summary、Next Action、Connection Status；详情内部提供进度、沟通、资料页签。
6. 建立 CSS Variables / Tailwind tokens：颜色、文字、间距、圆角、边框、阴影、层级、动效时长。
7. 使用真实 API 验证至少两项服务并存、任务、接管、消息、附件及 SSE；新增服务不得清空旧数据。审批和外部业务未接入时保持不可用，合成场景只在独立测试库中运行。
8. 建立开发态 Scenario Switcher，通过查询参数或开发抽屉切换状态；生产构建隐藏该入口。
9. 为 390px、1024px、1440px 建立响应式布局骨架。
10. 实现全局 loading、empty、error、offline、reconnecting、permission denied、manual review 页面状态。

本轮不实现所有业务细节，但工程必须可启动、路由可访问、布局无溢出、组件有真实中文文案。

完成后运行：
- npm run lint（如项目存在）
- npm run type-check 或 vue-tsc
- npm run build

修复全部阻断错误，并列出改动文件和启动命令。
```

---

## 4. GPT 插件共享组件与视觉系统提示词

```text
请在已初始化的 Vue 工程中实现高保真视觉系统和共享组件，不要只输出截图、设计说明或仅供参考的 HTML。

实现：
1. Design Tokens：颜色、字体、间距、圆角、边框、阴影、z-index、动效时长，并通过 CSS Variables / Tailwind theme 暴露。
2. AppShell、BuyerNavigation、ServiceListItem、ServiceSummary、NextActionPanel、ServiceProgressTimeline、ConnectionStatus。
3. Message：buyer / AI / human；accepted / processing / sent / delivered / failed。
4. Attachment：selected / uploading / uploaded / analyzing / ready / failed。
5. ServiceTask：pending / blocked / in_progress / completed / rejected / cancelled。
6. Approval：not_required / pending / approved / rejected / expired。
7. Case：draft / awaiting_approval / awaiting_user_confirmation / recorded / submitting / accepted / in_progress / completed / rejected / cancelled / manual_review。
8. Handoff：requested / queued / accepted / released / cancelled。
9. 地址选择、脱敏摘要、地址版本失效和重新确认。
10. 客服租约、首响 SLA、解决 SLA、升级、转派和结构化办结。
11. DataTable、Filters、Drawer、Dialog、Toast、Skeleton、EmptyState、ErrorState。
12. hover、focus-visible、active、disabled、loading、error、permission denied。
13. 390px、1024px、1440px 响应式行为。
14. 键盘操作、ARIA、触控尺寸、对比度和 reduced-motion。

要求：
- 每个组件使用明确的 TypeScript Props 和状态联合类型。
- 组件不得内置资格判断或业务状态迁移；只渲染后端投影并发送用户命令。
- 添加一个仅开发环境可见的 Component Gallery，展示全部状态变体。
- 所有组件在浅色、中性、克制的 TraceWeave 视觉系统中保持一致。
- 运行 type-check 与 build，修复错误。
```

---

## 5. 买家服务首页、我的服务与详情提示词

```text
在现有 Vue 工程中实现“迹序 TraceWeave AI Support”的服务首页、我的服务和服务详情。页面必须让买家立即知道：什么问题、处理到哪里、下一步做什么。

【整体结构】

访客与买家共用这些页面。访客的“我的服务”明确为本设备记录，登录买家只看本人账户与明确绑定的访客记录；登录或订单验证按当前动作需要触发，不妨碍首次咨询。导航不显示卖家工作台或角色切换器。

移动端 390px：
- 首页与列表使用单列、三项底部导航：开始服务、我的服务、帮助资料。
- 详情顶部：返回我的服务、问题标题、状态、联系人工。
- 当前必要动作在首屏直接展开，不藏在抽屉。
- 详情页签：进度与下一步、沟通记录、相关资料。默认进度页，操作长文自然滚动。
- 仅沟通页固定输入区并独立滚动消息，输入时让出底部导航位置，顶部返回仍可用；避免键盘与两层底栏相互遮挡。

桌面 1440px：
- 三项文字导航，主体宽 960–1120px，消息长文阅读宽度不超过 720px。
- 列表以问题为行，详情按摘要、当前动作、进度组织，不做永久任务侧栏或卡片墙。
- 辅助信息使用单层 Dialog 或资料页；客服三栏布局不用于买家。

【服务首页 /】

- 无服务：标题“S1 Pro 遇到了什么问题？”，直接提供问题输入与添加图片，提交成功后进入详情；失败保留输入。
- 有待办：优先展示待处理问题、最新进展和具体主动作，如“补充购买凭证”；其余服务点“查看全部”。
- 只有后台处理中：显示最新进度与“目前无需你操作”，保留查看详情入口。
- 所有情况均有“发起新问题”，打开输入区即可填写，不要求先关闭原服务。
- 资料、订单与联系支持为次级入口；语音、朗读、视频按需打开，不堆满工具栏。

【我的服务 /support/services】

- 默认进行中，可筛选需要我处理、处理中、已结束。
- 每项显示问题标题、产品、状态、下一步、最近更新时间和一个主动作。
- 标题示例“S1 Pro 清洁效果变差”，不能用“新会话 3”或最后一条消息代替。
- 用独立测试库创建两项真实服务，发起第三项必须保留前两项已提交消息与任务；草稿持久化按设计单独实现。
- 无业务单的排障同样出现在列表；结束项分别显示已解决、寄修完成、已引导联系商家或取消等真实结果。
- loading/error/empty 是三个不同状态。查询失败不能显示成没有服务。

【详情 /support/services/:service_ref】

- 默认进度与下一步，不要求用户翻聊天找按钮。
- 摘要固定回答问题、当前状态与下一步；当前必要动作只有一个可操作实例。
- 单步排障、补充凭证与订单验证可内嵌当前动作区，复用原有组件；方案确认和地址选择继续遵循审批/版本规则。
- 已完成步骤按需展开，多诉求保持独立状态，不用一个百分比掩盖未完成项。
- 点“补充说明”切到沟通并聚焦输入；沟通、进度和资料使用同一 service_ref/session。
- 历史消息按页加载，读旧消息时新消息不强制滚到底部；点击“回到最新”才跳转。
- 历史操作卡只显示结果或“查看当前步骤”，不留下过期确认按钮。
- 回访恢复当前步骤；已结束服务只读，问题再次出现时创建关联新服务并重新核验。

【复用业务组件】

1. 消息：买家、TraceWeave AI、人工客服。
2. 附件：上传、隔离检查、分析中、失败、重新上传。
3. 候选事实确认：用自然语言询问“这是 eufy S1 Pro T2080 扫地机器人吗？”，不展示置信度。
4. 信息补全：每次只收集一个必要信息，并说明用途。
5. 单步排障：当前步骤、预期现象、安全提醒、已解决/仍未解决/没看懂。
6. 服务事项：进度页内逐项显示多诉求状态、关联业务单和下一步；不把主要操作藏在任务中心抽屉。
7. Approval：等待审批、通过、拒绝、过期；pending 时不能出现确认按钮。
8. 确认方案：只展示 approved 或 not_required 的不可变摘要。
9. 地址：只显示脱敏摘要；可选择、新增或修改。地址变化后提示“方案已失效，正在重新生成”。
10. Handoff：排队中、客服已接入、已释放；显示无需重复描述。
11. Case Progress：每张业务单独立展示 recorded / accepted / in_progress / completed / rejected / cancelled / manual_review。
12. 最终满意度：只在全部任务、业务单和交接闭合且会话关闭后出现。

【必须生成的 Frame】

A. 首次求助首页、回访待办首页、两项服务并存的列表与服务详情。
B. 图片上传并处于隔离检查。
C. 图片分析失败，保留预览并请求重拍或文字描述。
D. 产品候选待用户确认。
E. 单步排障进行中。
F. 多诉求任务：排障进行中 + 查询质保 blocked + 服务进度 pending。
G. 订单归属验证：verification_required / pending / granted / denied / expired。
H. 等待业务审批；无确认按钮。
I. 审批通过后的方案确认。
J. 脱敏地址选择与地址版本变化导致方案失效。
K. 确认后显示 LOCAL-CASE-*，文案“信息已在本系统登记，等待提交或人工处理”。
L. 上游已受理与履约中。
M. manual_review：外部结果未知，正在核查，不重复创建业务单。
N. 人工排队与人工已接入。
O. 真人视频加入前同意 Dialog；默认不录制。
P. 视频弱网中断后回到同一文本会话。
Q. SSE 重连，输入和任务保持，不重复消息。
R. 全部任务闭合后的满意度。
S. 从列表恢复未完成服务，无需翻聊天可继续当前步骤。
T. 发起新问题后旧服务保留；从自助查询返回原详情。
U. 长对话分页、来源定位、历史加载失败与新消息提示。
V. 已结束服务的记录、再次发生、guest 凭据过期与详情无访问权。

【禁止】

不显示情绪分数、模型、Prompt、Token、节点、工具、置信度、规则 ID、审计或完整地址。不得把 recorded 写成“换货完成”。
```

---

## 6. `/support/*` 内置自助服务模块提示词

```text
设计 TraceWeave 同一应用内的 /support/* 自助服务模块，复用服务首页的 App Shell、账户、地区和当前服务上下文。

统一要求：
- 从详情进入时提供“返回本次服务”；独立浏览时无需创建会话。
- 完成搜索、选择资料、订单验证或服务查询后，用结构化结果返回原服务详情的当前动作。
- URL 不携带订单号、联系方式、自由文本、附件 URL 或 session_id。
- 桌面使用稳定 12 栏网格；移动端单列，筛选使用底部抽屉。
- 失败保留关键词、筛选、产品和上下文。

1. /support/search
- 标题“搜索支持内容”。
- 搜索建议按说明书、支持文章、FAQ、视频分组。
- 结果显示标题、类型、适用型号、版本、摘要、来源和“引用到当前会话”。
- 无结果：修改关键词、交给 AI 继续处理、联系人工。

2. /support/products
- 当前业务只显示 eufy S1 Pro / T2080 / RoboVac。
- 用产品名称、型号和功能图标展示，不放占位图；确需图片时遵守全局图片来源规则，不生成其他产品。
- 操作：“查看资料”“带着此产品继续对话”。

3. /support/products/:product_id
- 产品身份、型号、资料版本、适用地区。
- 说明书、维护指引、文章、视频。
- 显示当前会话已确认的产品状态，但不展示内部置信度。

4. /support/manuals
- 列表/表格优先，按类型、版本、地区筛选。
- 明确更新时间、适用型号、来源和下载/引用动作。

5. /support/orders
- 先显示用途和隐私说明。
- 订单号只发起归属验证，不直接查询并泄漏存在性。
- 状态：verification_required、pending、granted、denied、expired。
- granted 后才显示 found / not_found / error；error 不得设计成 not_found。
- not_found 不得自动显示为经销商订单。

6. /support/service-status
- 仅兼容跳转到 /support/services，不再创建独立页面。
- 业务进度位于 /support/services/:service_ref 的进度页，每张业务单独立显示状态、公开编号、更新时间、下一步和待用户动作。
- 正确区分 recorded、accepted、in_progress、completed、rejected、cancelled、manual_review。
- 多业务单不合并成一个总进度。

7. /support/contact
- Live Chat、邮件、热线、服务时间、人工入口。
- 真人视频只在客服已接入后从会话内开启，不在联系页直接发起。
- 反馈提交与售后业务单完全分开。
```

---

## 7. `/agent` 卖家工作台服务处理提示词

```text
设计 TraceWeave 卖家工作台的服务处理模块 /agent，仅供卖家（工作人员）。它是高密度、可审计、适合重复操作的浅色专业工具。审批、转派、复核在同一工作人员身份下按操作授权开放，不生成主管或审批者角色。

【布局】
- 1440px：左栏 280px，中栏 minmax(520px, 1fr)，右栏 360px。
- 1024px：左右栏按任务进入抽屉，中栏保持主区域。
- 390px：只提供受限摘要和“请使用桌面端处理”，不压缩三栏。

【顶部】
- TraceWeave 卖家工作台。
- 统一导航：服务处理、知识管理、数据分析；后两项进入 /operations 对应内容，不切换身份。
- Sandbox / Assisted / Live。
- SSE 在线、重连、离线。
- 当前工作人员、值班队列、全局搜索、账户；不放岗位身份选择器。

【左栏：人工队列与任务】

筛选：
- 待接管
- 人工请求
- 安全/投诉风险
- 证据冲突
- 规则未知
- 审批待办
- assisted 代办
- 异常对账
- 全部

每项显示：
- 服务问题标题、为何需要人工、下一项待办、最后更新时间、等待时长；最后一条消息仅作辅助预览。
- 服务端优先级与升级级别。
- assignee。
- lease_expires_at 倒计时。
- 首响 SLA、解决 SLA。
- service_task 数量与未完成数。
- 当前控制者、服务路径和会话状态。
- 当前只显示 Web 来源，不伪造外部电商平台。

状态：未领取、领取中、已领取、即将到期、续租中、转派中、SLA 超时、无值班人、已升级。

【中栏：会话、任务与人工回复】

- 顶部先展示简短问题摘要与当前阻塞点，接管/释放固定在顶栏，正文为该服务对应的沟通记录。
- 支持按关键词找消息、按摘要引用定位原文、回到最新；切换服务不串用消息、草稿和证据。
- 买家、AI 已发送消息、人工消息身份清晰。
- AI Copilot 草稿和真实发送编辑器物理分离。
- accepted + controller=human + 有效 controller_version 后才启用人工发送。
- 展示附件、排障卡、Service Task List、Approval、Case Progress。
- 人工回复、写备注、释放接管都不能自动完成 service_task。
- 人工办结打开结构化 Dialog：resolution_code、resolution_summary、evidence_refs、expected_version。
- 释放前提示未发送草稿、未完成任务、未决审批和业务单。
- 409 接管冲突后刷新真实控制者，不本地覆盖。

【右栏：处理摘要，证据按需展开】

默认处理摘要依次显示：买家诉求、已确认事实、已尝试步骤与用户反馈、已作承诺与履行状态、下一项待办。每条均可定位原文/证据；无约定时间时显示“未约定”，不自动推算承诺。内部备注不向买家公开，修改摘要不改写已发消息。

规则、工具、节点与审计作为次级详情，使用紧凑 Tabs：

1. Overview
- 当前阶段、controller、handoff、conversation。
- service_tasks 及依赖图。
- cases 与 approval_status。

2. Evidence
- confirmed / missing / conflict / inferred。
- 每条显示值、来源、时间和状态；不显示思维链。

3. Service Context
- service_boundary。
- order_access_status。
- order_lookup_status：found / not_found / error / not_checked。
- order_channel。
- dealer_authorization：authorized / unauthorized / ambiguous / not_checked。
- warranty_status。
- service_route、allowed_actions、blocked_actions。
- 订单、渠道、经销商、质保不得合并成一个“已通过”。

4. Knowledge
- 标题、章节、版本、摘要、来源状态。

5. Rules
- allowed / blocked / manual_review、原因码、规则版本。

6. Tools
- ok / error、耗时、关联编号、是否可重试、是否已对账。

7. Audit
- started / completed / failed、操作者、时间。

8. Handoff & Work Queue
- 接管、续租、转派、释放、SLA、结构化办结。

【必须生成的状态】

A. AI 自动处理中。
B. 用户请求人工，任务尚未领取。
C. 客服领取中并等待服务端确认。
D. 已接管，人工编辑器启用，AI 外发停止。
E. 两名客服竞争接管，409 冲突。
F. 租约即将到期与续租失败。
G. 首响 SLA 超时并转派。
H. 无值班人，保持 waiting_human 并告警。
I. 证据冲突。
J. order_access_status 未 granted，禁止查询订单详情。
K. 订单查询 error，与 not_found 视觉不同。
L. 经销商授权 ambiguous。
M. approval pending；审批不取得会话发送权。
N. approval rejected / expired。
O. recorded 等待提交；不得显示完成。
P. external result unknown，进入 manual_review 与对账。
Q. 结构化人工办结 Dialog。
R. service_task 仍未闭合，拒绝关闭会话。
S. SSE 断线与快照恢复。
T. 知识候选 submitted，等待审核。
U. 当前工作人员缺少某项操作权限，显示受限原因；不引导“切换为审批者”。

【视觉】

中性浅色、表格和列表优先、信息密度高、分组稳定。不要深色终端、霓虹、玻璃拟态、流程节点动画或大 KPI 卡片。
```

---

## 8. `/operations` 卖家工作台知识与分析提示词

```text
设计 TraceWeave 卖家工作台的 /operations 模块，面向同一卖家（工作人员）身份。复用 /agent 的工作台壳、账户和“服务处理 / 知识管理 / 数据分析”导航，采用桌面优先的表格布局。不新增运营、知识负责人、评测人员或规则负责人等角色及登录入口。

模块内导航（知识候选属于知识管理，其余属于数据分析）：
- 知识候选
- 会话分析
- 知识覆盖
- 规则质量
- 人工队列质量
- 业务执行与对账

当前不生成第三方渠道运行页面。

1. 知识候选
- 状态：待脱敏、待审核、待评测、已发布、已拒绝、已回滚。
- 表格字段：问题摘要、产品、来源会话、证据数、隐私状态、风险、提交人、版本、更新时间、状态。
- 右侧抽屉：建议答案、适用条件、证据引用、风险、失效时间、隐私检查。
- 脱敏、审核、评测、发布、回滚是不同权限动作。
- 同一工作人员按授权操作，不切换审核员或发布员身份；来源会话与证据仍按对象范围授权。

2. 会话分析
- automation_outcome、handoff、case、conversation 分别统计。
- 升级原因、平均轮数、接管时延、多诉求完成率、关闭门控阻断原因。
- 指标标注外部基线 / 设计目标 / 实测结果、时间范围、样本量、数据版本。

3. 知识覆盖
- 无答案查询、冲突来源、低命中文档、版本过期、产品/地区覆盖缺口。
- 表格、分组列表和详情抽屉。

4. 规则质量
- 非授权误放行、订单 error 误判、产品歧义、质保未知、规则未覆盖、审批绕过。
- 可追溯到脱敏会话、规则版本和评测批次。

5. 人工队列质量
- 首响 SLA、解决 SLA、租约到期、转派次数、升级级别、无值班人、结构化办结完整率。
- 区分客服接管、审批、assisted 代办和异常对账任务。

6. 业务执行与对账
- recorded、submitting、accepted、in_progress、completed、manual_review。
- Outbox/Inbox、外部回执、未知结果、补偿与重复提交候选。
- 不能用 HTTP 200 或本地编号推导业务完成。

必须生成 loading、empty、无筛选结果、permission denied、请求失败、数据版本过期、暂无实测数据、危险操作确认。

视觉使用白色与浅灰、紧凑筛选、稳定列宽、右侧详情抽屉；图表只服务诊断，不做装饰性 Dashboard。
```

---

## 9. 真人视频与媒体提示词

```text
设计 TraceWeave 人工真人视频客服的媒体层。它不是独立产品，不是首页入口，只在同一买家会话与客服会话中作为可降级增强能力。

前置条件：
- handoff_status=accepted
- controller=human
- 买家明确同意
- 双方拥有当前会话的短时媒体凭据

买家端流程：
1. 人工客服提出视频协助建议。
2. 同意 Dialog 说明用途、摄像头/麦克风权限、默认不录制、可随时退出。
3. 用户确认后进入等待客服加入。
4. 视频层包含对方画面、本地小窗、静音、摄像头、切换设备、网络状态、退出。
5. 退出视频后回到原文本会话，并保留所有任务和业务状态。

客服端流程：
1. 只在已接管会话显示“邀请视频”。
2. 显示用户是否已同意、凭据剩余时间和网络状态。
3. 退出、接管释放、权限撤销或凭据过期后立即关闭媒体。

异常：
- 权限拒绝
- 客服未加入
- 弱网
- TURN 失败
- 摄像头不可用
- 用户撤回同意
- 凭据过期

每个异常都回到同一文本会话，不改变 automation、case、task 或 conversation 事实。默认不显示录制按钮。
```

---

## 10. GPT 插件端到端实现与回归提示词

```text
请直接在现有 Vue 3 工程中接实际 API 串联以下端到端场景。合成数据只能进入独立测试库；不得在产品界面加场景切换或假成功。外部能力缺失如实显示。不要只生成静态流程图、截图或设计说明。

产品：eufy S1 Pro / T2080 / RoboVac。

主流程：
1. /：买家提出设备清洁异常并上传照片，提交成功后进入 /support/services/:service_ref。下文所有买家处理均在此详情中继续。
2. 附件通过隔离检查，系统请求确认产品身份。
3. 系统创建三个 service_task：故障排障、订单/质保验证、查看已有服务进度。
4. 单步排障后用户选择“仍未解决”。
5. /support/orders：订单访问状态 verification_required，用户完成归属验证。
6. 返回原服务详情：任务更新；订单查询 not_found，但不自动推断经销商。
7. 用户补充国家、卖家和凭证；经销商授权与质保独立核验。
8. 系统生成服务方案，规则要求审批；买家端只显示“等待审批”。
9. /agent：具有审批操作授权的工作人员看到 proposal_hash 摘要并完成审批，但未接管会话，不切换为额外岗位角色。
10. 原服务详情：审批通过，买家复核方案中已有的脱敏地址并确认；若修改地址，旧方案和审批失效，必须重新生成、审批和确认。
11. 系统显示 LOCAL-CASE-* 和“已登记”，不显示完成。
12. Worker 提交后显示 accepted，再进入 in_progress。
13. 外部结果暂时未知，进入 manual_review，不重复创建业务单。
14. 客服队列出现异常对账任务；客服领取，展示租约和 SLA。
15. 客服结构化办结并补充证据；完成谓词通过后业务单 completed。
16. 其他 service_task 全部闭合、交接结束，会话才 closed 并出现最终满意度。
17. 在我的服务中查看该服务结果与沟通记录；新建另一问题仍可回看原服务。

实现以下可切换分支：
- 订单查询 error：直接人工核查，不显示 not_found。
- 非授权经销商：允许基础排障，阻断官方售后，引导联系商家。
- 地址修改：旧 proposal 和 approval 失效，重新生成、审批和确认。
- 多客服接管冲突：只有一人成功。
- 租约到期与无值班人：保持 waiting_human 并告警。
- 真人视频权限拒绝或弱网：回到同一文本会话。
- SSE 游标过期：拉取快照恢复，不重复消息和业务命令。
- 同一工作人员无审批或发布操作授权：拒绝对应动作；访客/买家或跨队列访问同样拒绝。

工程要求：
- 买家端验证 390px、1024px、1440px。
- 卖家工作台服务处理验证 1024px、1440px。
- 同一工作台知识与分析验证 1440px，跨模块不切换身份。
- 使用开发态 Scenario Switcher 切换主流程和异常分支；生产环境隐藏。
- route、身份、能力、任务和前置条件以真实 API/类型为准，不作为买家 UI 的技术说明；目标四轴/审批未实现时不得伪造结果。
- 所有跨页操作保持原服务身份；多服务的消息、任务、草稿、事件游标分别隔离。
- 添加自动化场景覆盖：首页 → 服务详情 → 订单验证 → 原详情 → 客服 → 原详情；以及第二项服务创建后第一项仍可恢复。
- 验证手机首屏当前动作、历史分页阅读锚点、旧确认卡不可执行和 /support/service-status 兼容跳转。
- 运行 type-check、build 和测试，修复全部阻断问题。
- 最终报告改动文件、测试结果、截图/预览入口和仍未接入的外部能力。
```

---

## 11. 通用负向提示词

```text
Negative constraints:

不要复用 ui-landing.html、ui-prototype.html、ui-consumer.html 的布局、截图、DOM、配色或组件结构。
不要设计独立官网、Support Center 首页、商城、营销落地页或第二套 AI 应用。
不要把 /ai-support、/buyer 设计成公开主入口。
不要把 /support/* 做成与会话断开的外部站点。
不要新增主管、审批者、审核员、发布员、运营或知识负责人等产品角色、独立登录页或岗位切换器。
不要把 /agent 和 /operations 做成两套工作人员身份；不要因角色简化而绕过接管、审批、买家确认或知识发布流程。
不要生成 ChatGPT 式历史聊天侧栏，或把“我的服务”仅改名后继续展示聊天标题。
不要把下一步藏在旧聊天、手机任务抽屉或另一个进度页面。
不要在开始新问题时清空旧服务，或用一份全局草稿覆盖不同服务。
不要把保存全部消息等同每轮给模型输入全部聊天或整个 State。
不要生成 S1 Pro 以外的业务产品，不要把 S1 Pro 设计成吸奶器。
不要臆造设备外观、错误码官方含义、真实订单、客户身份或实测指标。
不要赛博朋克、深色霓虹、紫色渐变、玻璃拟态、发光边框、漂浮 AI 球、机器人插画、粒子背景或超大营销 Hero。
不要卡片墙、卡片套卡片、过度圆角、厚重阴影或装饰性 KPI。
不要向买家显示模型、Prompt、Token、节点、工具名、置信度、情绪评分、规则 ID、审计或思维链。
不要把 order not_found 当作 dealer order，不要把 dealer authorized 当作 in warranty。
不要在 order_access_status 未 granted 时泄漏订单是否存在。
不要把 approval、handoff、human reviewing 混为一谈。
不要把 recorded、accepted、in_progress、completed 混为一谈。
不要把人工接管、发送消息、写备注或释放会话当作 service_task 已完成。
不要因一张业务单完成而隐藏其他未完成诉求。
不要在当前版本伪造天猫、京东、抖音会话或平台投递状态。
不要生成 TKT-* 伪外部编号；Sandbox 使用 LOCAL-CASE-* 并说明只是本系统登记。
不要显示完整地址、手机号、订单详情或未脱敏附件。
不要在真人视频未接管、未同意或凭据无效时开放加入；默认不录制。
不要只靠颜色表达状态。
不要省略 loading、empty、error、offline、reconnecting、permission denied、conflict、manual review、SLA 超时和数据未发放状态。
不要让文本、按钮、工具栏、表格、固定输入区在 390px、1024px、1440px 下溢出或遮挡。
```
