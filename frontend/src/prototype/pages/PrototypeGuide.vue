<script setup lang="ts">
import { Download, RefreshCcw, Route, ServerCog, ShieldCheck } from '@lucide/vue'
import { RouterLink } from 'vue-router'
import { usePrototypeStore } from '../store'

const store = usePrototypeStore()
const buyerPages = [
  ['/prototype', '服务首页', '问题入口、继续服务、快捷业务与产品入口'],
  ['/prototype/products', '产品目录', '分类、搜索、浏览方式和服务适配范围'],
  ['/prototype/products/a085g00000GjKGLAA3', '产品详情', '真实公开字段、资料、FAQ 与发起服务'],
  ['/prototype/search', '统一搜索', '产品、公开资料与本人服务分组结果'],
  ['/prototype/services', '我的服务', '下一步导向的服务列表与筛选'],
  ['/prototype/services/TW-20260927-018', '服务详情', '多诉求、时序、资料、人工与方案确认'],
  ['/prototype/orders', '订单与发票', '查询成功、无结果与失败状态'],
  ['/prototype/contact', '联系支持', '原服务接续、电话与视频降级'],
  ['/prototype/account', '账户与地址', '资料、地址与通知偏好'],
  ['/prototype/login', '身份入口', '访客、买家与工作人员视角切换'],
]
const staffPages = [
  ['/prototype/staff/services', '服务处理', '队列、服务过程、处理摘要和资料推送'],
  ['/prototype/staff/knowledge', '知识管理', '候选、审核、发布、驳回与回滚'],
  ['/prototype/staff/products', '产品档案管理', '产品信息、适配范围和资料关联'],
  ['/prototype/staff/analytics', '服务分析', '示例状态、诉求与待办分布'],
]

function reset() {
  if (window.confirm('确认恢复初始示例？当前原型中的操作记录将被清除，真实业务数据不受影响。')) store.reset()
}
</script>

<template>
  <div class="pt-page pt-guide-page">
    <header class="pt-page-heading">
      <div><p class="pt-kicker">PROTOTYPE MAP</p><h1>原型导航与接入说明</h1><p>用于完整检查产品结构、交互状态和数据替换边界。</p></div>
      <div class="pt-button-row">
        <button class="pt-button secondary" @click="store.exportData()"><Download :size="17" /> 导出当前数据</button>
        <button class="pt-button secondary" @click="reset"><RefreshCcw :size="17" /> 恢复初始示例</button>
      </div>
    </header>

    <section class="pt-guide-principles">
      <article><Route :size="22" /><strong>两条路径，一个底层模型</strong><p>产品资料可独立查阅；售后入口统一收敛到服务轨迹。</p></article>
      <article><ShieldCheck :size="22" /><strong>原型不冒充真实能力</strong><p>订单核验、模型判断、视频、业务登记均展示明确接入状态。</p></article>
      <article><ServerCog :size="22" /><strong>页面消费稳定合同</strong><p>用 API Adapter 替换本地 Store 后，路由和组件结构无需重做。</p></article>
    </section>

    <div class="pt-guide-grid">
      <section>
        <div class="pt-section-title"><div><p class="pt-kicker">BUYER EXPERIENCE</p><h2>买家端页面</h2></div><span>{{ buyerPages.length }}</span></div>
        <RouterLink v-for="([path, title, description], index) in buyerPages" :key="path" :to="path">
          <b>{{ String(index + 1).padStart(2, '0') }}</b><div><strong>{{ title }}</strong><p>{{ description }}</p></div><span>打开</span>
        </RouterLink>
      </section>
      <section>
        <div class="pt-section-title"><div><p class="pt-kicker">SELLER WORKSPACE</p><h2>工作人员页面</h2></div><span>{{ staffPages.length }}</span></div>
        <RouterLink v-for="([path, title, description], index) in staffPages" :key="path" :to="path">
          <b>{{ String(index + 1).padStart(2, '0') }}</b><div><strong>{{ title }}</strong><p>{{ description }}</p></div><span>打开</span>
        </RouterLink>
      </section>
    </div>

    <section class="pt-adapter-note">
      <div><p class="pt-kicker">DATA ADAPTER</p><h2>后续灌入数据时替换什么</h2></div>
      <div class="pt-contract-grid">
        <article><strong>Catalog API</strong><code>Product / Resource</code><p>产品、规格、配件、正文、媒体地址与版本。</p></article>
        <article><strong>Service API + SSE</strong><code>Service / RequestItem / Event</code><p>创建、推进、人工接管、消息与实时状态。</p></article>
        <article><strong>Business Adapters</strong><code>Order / Warranty / Proposal</code><p>归属核验、规则结论、审批、登记与回执。</p></article>
        <article><strong>Governance API</strong><code>KnowledgeCandidate</code><p>候选、审核、检查、发布、版本与回滚。</p></article>
      </div>
      <p>当前实现保存在 <code>frontend/src/prototype/</code>，不读取现有业务数据库。字段沿用 snake_case，初始内容集中在 <code>data.ts</code>，状态命令集中在 <code>store.ts</code>。</p>
    </section>
  </div>
</template>
