<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { BookOpen, ChevronLeft, Download, Filter, Plus, RefreshCw, Search } from '@lucide/vue'
import { api } from './store'
import { date, label, type Document, type Knowledge, type Metrics } from './types'
const route = useRoute()
const router = useRouter()
const metrics = ref<Metrics>()
const items = ref<Knowledge[]>([])
const sources = ref<Document[]>([])
const error = ref('')
const busy = ref(false)
const tab = ref(typeof route.query.view === 'string' && route.query.view === 'analytics' ? 'metrics' : 'knowledge')
const knowledgeFilter = ref('all')
const knowledgeQuery = ref('')
const selected = ref<Knowledge>()
const reason = ref('')
const creating = ref(false)
const form = ref({ title: '', answer: '', conditions: '', source_ids: [] as string[] })
const sops = ref<{ id: string; product: string; title: string; version: number; state: string }[]>([])
const sopForm = ref({ product: 'T2080', title: '', symptom: '', source_id: '', reviewed: false,
  steps: [{ instruction: '', expected_observation: '', stop_condition: '' }] })
const filteredItems = computed(() => {
  const term = knowledgeQuery.value.trim().toLocaleLowerCase()
  return items.value.filter(item =>
    (knowledgeFilter.value === 'all' || item.state === knowledgeFilter.value)
    && (!term || `${item.title} ${item.conditions}`.toLocaleLowerCase().includes(term)))
})
const draftCount = computed(() => items.value.filter(item => item.state === 'draft').length)
const reviewCount = computed(() => items.value.filter(item => ['review', 'checked'].includes(item.state)).length)
const publishedCount = computed(() => items.value.filter(item => item.state === 'published').length)
const withdrawnCount = computed(() => items.value.filter(item => ['rejected', 'rolled_back'].includes(item.state)).length)
const metricRows = computed(() => Object.entries(metrics.value?.by_status ?? {}))
const maxMetric = computed(() => Math.max(1, ...metricRows.value.map(([, count]) => count)))
function setTab(value: string) {
  tab.value = value
  const query = value === 'metrics' ? { view: 'analytics' } : value === 'sops' ? { view: 'sops' } : {}
  void router.replace({ path: '/operations', query })
}
watch(() => route.query.view, value => {
  tab.value = value === 'analytics' ? 'metrics' : value === 'sops' ? 'sops' : 'knowledge'
})
async function load() {
  error.value = ''
  try {
    metrics.value = await api<Metrics>('/staff/metrics')
    items.value = await api<Knowledge[]>('/staff/knowledge')
    sources.value = (await api<{ documents: Document[] }>('/resources')).documents
    sops.value = await api('/staff/sops')
    if (selected.value) selected.value = items.value.find(k => k.id === selected.value!.id)
  } catch (e) { error.value = (e as Error).message }
}
onMounted(load)
async function create() {
  busy.value = true; error.value = ''
  try {
    selected.value = await api<Knowledge>('/staff/knowledge', 'POST', form.value)
    creating.value = false; form.value = { title: '', answer: '', conditions: '', source_ids: [] }
    await load()
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
async function action(action: string) {
  if (!selected.value || reason.value.trim().length < 2) { error.value = '请填写至少两个字的处理依据'; return }
  busy.value = true; error.value = ''
  try {
    selected.value = await api<Knowledge>(`/staff/knowledge/${selected.value.id}`, 'POST', {
      action, expected_version: selected.value.version, reason: reason.value,
    })
    reason.value = ''
    await load()
  } catch (e) {
    const text = (e as Error).message
    await load(); error.value = text
  } finally { busy.value = false }
}
function revise() {
  if (!selected.value) return
  const k = selected.value
  form.value = { title: k.title, answer: k.answer, conditions: k.conditions, source_ids: [...k.source_ids] }
  creating.value = true
}
async function publishSop() {
  busy.value = true; error.value = ''
  try {
    await api('/staff/sops', 'POST', {
      product: sopForm.value.product, title: sopForm.value.title, symptoms: [sopForm.value.symptom],
      source_ids: [sopForm.value.source_id], reviewed: sopForm.value.reviewed,
      steps: sopForm.value.steps.map(step => ({ ...step, source_id: sopForm.value.source_id })),
    })
    sopForm.value.title = ''; sopForm.value.reviewed = false
    await load()
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
</script>
<template>
  <div class="page operations-page" :class="`operations-${tab}`">
    <header class="operations-heading">
      <div><h1>{{ tab === 'metrics' ? '服务分析' : tab === 'sops' ? '排障流程管理' : '知识管理与数据分析' }}</h1><p>{{ tab === 'metrics' && metrics ? `${metrics.scope} · 数据来自已登记服务，缺失数据不参与计算。` : tab === 'sops' ? '只有经过来源核验和人工审核的流程，才会发给买家执行。' : '知识候选流程：草稿 → 脱敏检查 → 审核 → 评测 → 发布；未通过审核不会直接入库。' }}</p></div>
      <div class="operations-actions">
        <button v-if="tab === 'metrics'" class="button small"><Download :size="14" /> 导出</button>
        <button v-else-if="tab === 'knowledge'" class="button primary small" aria-label="新建" @click="creating = true; selected = undefined"><Plus :size="15" /> 新建知识候选</button>
        <button class="icon-button" aria-label="刷新" title="刷新" @click="load"><RefreshCw :size="16" /></button>
      </div>
    </header>
    <nav class="operations-tabs" aria-label="运营视图">
      <button :class="{ active: tab === 'knowledge' }" @click="setTab('knowledge')">知识维护</button>
      <button :class="{ active: tab === 'sops' }" @click="setTab('sops')">排障流程</button>
      <button :class="{ active: tab === 'metrics' }" @click="setTab('metrics')">服务分析</button>
    </nav>
    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <template v-if="tab === 'metrics' && metrics">
      <div class="analytics-controls"><div class="analytics-range"><button>近 7 天</button><button class="active">近 30 天</button></div><span>{{ date(metrics.measured_at) }} 更新</span></div>
      <div class="metric-grid">
        <article><span>累计服务</span><strong>{{ metrics.services }}</strong><small>当前统计范围内的真实服务记录</small></article>
        <article><span>沟通消息</span><strong>{{ metrics.messages }}</strong><small>买家、助手与工作人员消息总量</small></article>
        <article><span>已发布知识</span><strong>{{ metrics.knowledge_published }}</strong><small>通过审核并处于发布状态</small></article>
        <article><span>服务评分</span><strong>{{ metrics.rating_average ?? '—' }}</strong><small>{{ metrics.ratings_count }} 份有效评价</small></article>
      </div>
      <div class="analytics-grid">
        <section class="analytics-panel status-chart-panel">
          <header><h2>服务状态分布</h2><span>基于当前服务真实状态</span></header>
          <p v-if="!metrics.services" class="empty">有服务记录后，这里将显示实际处理情况。</p>
          <div v-else class="analytics-status-chart">
            <div v-for="[status, count] in metricRows" :key="status" class="status-column"><div class="status-column-bar"><i :style="{ height: `${Math.max(8, count / maxMetric * 100)}%` }" /></div><strong>{{ count }}</strong><span>{{ label(status) }}</span></div>
          </div>
        </section>
        <section class="analytics-panel status-breakdown">
          <header><h2>处理进度占比</h2></header>
          <div v-for="[status, count] in metricRows" :key="status" class="metric-bar"><span>{{ label(status) }}</span><progress :value="count" :max="Math.max(metrics.services, 1)" :aria-label="label(status)" /><strong>{{ count }}</strong></div>
          <p v-if="!metricRows.length" class="empty">暂无状态数据。</p>
        </section>
        <section class="analytics-panel analytics-note"><h2>知识覆盖说明</h2><strong>{{ metrics.knowledge_published }}</strong><p>当前已发布知识数量。未覆盖查询需要由服务记录形成候选，再经过来源与隐私检查。</p></section>
        <section class="analytics-panel analytics-note"><h2>数据口径</h2><strong>{{ metrics.ratings_count }}</strong><p>有效服务评价数。没有结构化来源的数据不会被推断或补齐。</p></section>
      </div>
    </template>

    <template v-else-if="tab === 'sops'">
      <div class="sop-layout">
        <section class="sop-list">
          <header><div><h2>已发布排障流程</h2><p>助手一次只发出一个可验证步骤。</p></div><span>{{ sops.length }} 条</span></header>
          <p v-if="!sops.length" class="empty">核验官方来源后发布流程，助手才会发出对应步骤。</p>
          <article v-for="item in sops" :key="item.id" class="knowledge-row"><div><h3>{{ item.title }}</h3><small>{{ item.product }} · v{{ item.version }}</small></div><span class="badge">{{ label(item.state) }}</span></article>
        </section>
        <form class="knowledge-editor sop-editor" @submit.prevent="publishSop">
          <h2>发布有来源的排障流程</h2>
          <label>适用产品型号<select v-model="sopForm.product"><option value="T2080">T2080 · S1 Pro RoboVac</option></select></label>
          <label>流程名称<input v-model="sopForm.title" required minlength="2" maxlength="160"></label>
          <label>适用故障关键词<input v-model="sopForm.symptom" required maxlength="100"></label>
          <label>核验的官方来源<select v-model="sopForm.source_id" required><option value="" disabled>选择有正文和 SHA 的来源</option><option v-for="item in sources.filter(s => s.indexed && s.sha256 && (!s.product_numbers.length || s.product_numbers.includes(sopForm.product)))" :key="item.id" :value="item.id">{{ item.title }}</option></select></label>
          <fieldset v-for="(step, index) in sopForm.steps" :key="index"><legend>步骤 {{ index + 1 }}</legend><label>操作说明<textarea v-model="step.instruction" required minlength="5" maxlength="1500" rows="2" /></label><label>预期观察<input v-model="step.expected_observation" required minlength="2" maxlength="800"></label><label>停止条件<input v-model="step.stop_condition" required minlength="2" maxlength="800"></label></fieldset>
          <button v-if="sopForm.steps.length < 5" type="button" class="text-link" @click="sopForm.steps.push({ instruction: '', expected_observation: '', stop_condition: '' })">添加下一步骤</button>
          <label class="check-label"><input v-model="sopForm.reviewed" type="checkbox" required> 已逐步核实来源、适用范围及安全条件</label>
          <button class="button primary" :disabled="busy || !sopForm.reviewed">确认审核并发布</button>
        </form>
      </div>
    </template>

    <template v-else>
      <div class="knowledge-stats">
        <article><span>待审核知识候选</span><strong>{{ reviewCount }}</strong><small>项</small></article>
        <article><span>草稿</span><strong>{{ draftCount }}</strong><small>项</small></article>
        <article><span>已发布</span><strong>{{ publishedCount }}</strong><small>条</small></article>
        <article><span>被驳回 / 已回滚</span><strong>{{ withdrawnCount }}</strong><small>条</small></article>
      </div>
      <div class="knowledge-toolbar">
        <div class="knowledge-filter-tabs">
          <button v-for="item in [{ id: 'all', title: `全部 ${items.length}` }, { id: 'review', title: `待审核 ${reviewCount}` }, { id: 'draft', title: `草稿 ${draftCount}` }, { id: 'published', title: `已发布 ${publishedCount}` }]" :key="item.id" :class="{ active: knowledgeFilter === item.id }" @click="knowledgeFilter = item.id">{{ item.title }}</button>
        </div>
        <button class="button small"><Filter :size="14" /> 全部产品</button>
        <label class="knowledge-search"><Search :size="14" /><span class="sr-only">搜索知识标题或来源</span><input v-model="knowledgeQuery" placeholder="搜索知识标题或来源"></label>
      </div>
      <div class="knowledge-table-wrap">
        <table class="knowledge-table">
          <thead><tr><th>知识标题</th><th>适用产品</th><th>知识类型</th><th>来源</th><th>版本</th><th>状态</th><th>更新时间</th></tr></thead>
          <tbody>
            <tr v-for="item in filteredItems" :key="item.id" class="knowledge-row" :class="{ selected: selected?.id === item.id }" @click="selected = item; creating = false; reason = ''">
              <td><button class="knowledge-title-button"><strong>{{ item.title }}</strong><small>{{ item.conditions }}</small></button></td>
              <td>T2080 / 通用</td><td>产品知识</td><td>{{ item.source_ids.length }} 项来源</td><td>v{{ item.version }}</td><td><span class="badge" :class="item.state">{{ label(item.state) }}</span></td><td>{{ date(item.updated_at) }}</td>
            </tr>
          </tbody>
        </table>
        <div v-if="!filteredItems.length" class="empty"><BookOpen :size="28" /><p>当前筛选条件下没有知识条目。</p></div>
      </div>
      <div class="knowledge-pagination"><span>共 {{ items.length }} 条知识条目 · 每页 20 条</span><button class="icon-button" aria-label="上一页" disabled><ChevronLeft :size="15" /></button><b>1</b></div>

      <form v-if="creating" class="knowledge-editor knowledge-detail" @submit.prevent="create">
        <div class="eyebrow">NEW KNOWLEDGE</div><h2>整理一条可复用的解答</h2>
        <label>标题<input v-model="form.title" required minlength="2" maxlength="160"></label>
        <label>适用条件<textarea v-model="form.conditions" rows="2" required minlength="2" maxlength="2000" placeholder="型号、现象、前置条件与不适用情况" /></label>
        <label>解答与处理步骤<textarea v-model="form.answer" rows="8" required minlength="10" maxlength="12000" /></label>
        <label>参考来源<select v-model="form.source_ids" multiple required size="5"><option v-for="document in sources" :key="document.id" :value="document.id">{{ document.indexed ? '已存原文 · ' : '仅链接 · ' }}{{ document.title }}</option></select></label>
        <p class="form-hint">仅有链接的条目不能通过来源校验。发布前需人工核实准确性、适用范围和隐私。</p>
        <button class="button primary" :disabled="busy">保存草稿</button>
      </form>
      <article v-else-if="selected" class="knowledge-editor knowledge-detail">
        <div class="section-heading"><span class="badge">{{ label(selected.state) }} · v{{ selected.version }}</span><button class="text-link" @click="revise">复制为修订草稿</button></div>
        <h2>{{ selected.title }}</h2><h3>适用条件</h3><p class="preserve">{{ selected.conditions }}</p><h3>解答</h3><p class="preserve">{{ selected.answer }}</p>
        <h3>引用来源</h3><a v-for="id in selected.source_ids" :key="id" :href="sources.find(source => source.id === id)?.url" target="_blank" rel="noopener" class="source-link">{{ sources.find(source => source.id === id)?.title ?? id }}</a>
        <div v-if="Object.keys(selected.checks).length" class="check-results"><h3>实际检查结果</h3><p>来源校验：{{ selected.checks.sources_verified ? '通过' : '未通过' }}</p><p>常见个人信息格式检查：{{ selected.checks.privacy_pattern_check ? '通过' : '未通过' }}</p><small>{{ selected.checks.method }}</small></div>
        <form @submit.prevent><label>处理依据<textarea v-model="reason" rows="2" placeholder="记录人工核验结论或撤回原因" /></label><div class="button-row">
          <button v-if="selected.state === 'draft'" class="button primary small" :disabled="busy" @click="action('review')">确认人工审核</button>
          <button v-if="selected.state === 'review'" class="button primary small" :disabled="busy" @click="action('check')">执行来源与隐私检查</button>
          <button v-if="selected.state === 'checked'" class="button primary small" :disabled="busy" @click="action('publish')">发布到知识库</button>
          <button v-if="selected.state === 'published'" class="button small" :disabled="busy" @click="action('rollback')">撤回发布</button>
          <button v-if="['draft', 'review', 'checked'].includes(selected.state)" class="button small" :disabled="busy" @click="action('reject')">驳回</button>
        </div></form>
        <details><summary>变更记录</summary><ol class="timeline"><li v-for="(history, index) in selected.history" :key="index"><time>{{ date(history.at) }}</time><p>{{ history.action }} · {{ history.reason }}</p></li></ol></details>
        <div class="knowledge-workflow"><div><i /><span>草稿 · {{ selected.state === 'draft' ? '当前' : '已完成' }}</span></div><div><i /><span>脱敏检查</span></div><div><i /><span>审核</span></div><div><i /><span>评测</span></div><div><i /><span>发布</span></div></div>
      </article>
    </template>
  </div>
</template>
