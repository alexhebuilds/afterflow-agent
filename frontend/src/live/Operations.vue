<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowDown, ArrowUp, BookOpen, ChevronLeft, ChevronRight, Download, Package, Plus, RefreshCw, Search, Trash2 } from '@lucide/vue'
import { api, usePortal } from './store'
import { date, label, type Document, type Knowledge, type Metrics, type ProductSummary } from './types'
const route = useRoute()
const router = useRouter()
const portal = usePortal()
const metrics = ref<Metrics>()
const items = ref<Knowledge[]>([])
const sources = ref<Document[]>([])
const products = ref<ProductSummary[]>([])
const error = ref('')
const busy = ref(false)
const metricRange = ref(30)
const tab = ref(route.query.view === 'analytics'
  ? 'metrics'
  : route.query.view === 'sops' ? 'sops'
    : route.query.view === 'products' ? 'products' : 'knowledge')
const knowledgeFilter = ref('all')
const knowledgeProduct = ref('all')
const knowledgeQuery = ref('')
const productQuery = ref('')
const knowledgePage = ref(1)
const knowledgePageSize = 20
const selected = ref<Knowledge>()
const sourceById = (id: string) => sources.value.find(source => source.id === id)
const reason = ref('')
const rightsConfirmed = ref(false)
const redactionConfirmed = ref(false)
const creating = ref(false)
const form = ref({ title: '', answer: '', conditions: '', source_ids: [] as string[] })
const sops = ref<{ id: string; product: string; title: string; version: number; state: string;
  created_by: string; reviewed_by: string | null }[]>([])
const rulePackages = ref<{ id: string; name: string; version: string; state: string;
  sha256: string; created_by: string; reviewed_by: string | null }[]>([])
const localNow = new Date()
const today = new Date(localNow.getTime() - localNow.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
const isoDate = (value: string) => value ? new Date(value).toISOString() : null
const sopForm = ref({ product: 'T2080', title: '', symptom: '', source_id: '',
  countries: '', channels: '', effective_from: today, effective_to: '',
  steps: [{ instruction: '', expected_observation: '', stop_condition: '', next_not_resolved: 'next' }] })
const ruleForm = ref({ name: '', version: '', product: 'T2080', action: 'replenishment',
  enabled: true, manual_review: true, required_fields: '', reason: 'ACTION_DISABLED_BY_POLICY',
  countries: '', channels: '', effective_from: today, effective_to: '' })
const filteredItems = computed(() => {
  const term = knowledgeQuery.value.trim().toLocaleLowerCase()
  return items.value.filter(item =>
    (knowledgeFilter.value === 'all'
      || (knowledgeFilter.value === 'review'
        ? ['submitted', 'review', 'checked'].includes(item.state)
        : item.state === knowledgeFilter.value))
    && (knowledgeProduct.value === 'all'
      || knowledgeProducts(item).includes(knowledgeProduct.value))
    && (!term || `${item.title} ${item.conditions}`.toLocaleLowerCase().includes(term)))
})
// 从来源文档的真实 product_numbers 派生每条知识的适用产品
function knowledgeProducts(item: Knowledge) {
  return [...new Set(item.source_ids.flatMap(id =>
    sources.value.find(source => source.id === id)?.product_numbers ?? []))]
}
const knowledgeProductOptions = computed(() => {
  const counts = new Map<string, number>()
  for (const item of items.value) {
    for (const pn of knowledgeProducts(item)) counts.set(pn, (counts.get(pn) ?? 0) + 1)
  }
  return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
})
const productOptions = computed(() => products.value
  .filter(item => item.model_number)
  .map(item => ({ pn: item.model_number!, title: `${item.model_number} · ${item.product_name}` })))
const filteredProducts = computed(() => {
  const term = productQuery.value.trim().toLocaleLowerCase()
  return products.value.filter(item => !term || `${item.product_name} ${item.model_number ?? ''} ${item.category_path.join(' ')}`.toLocaleLowerCase().includes(term))
})
const knowledgePages = computed(() => Math.max(1, Math.ceil(filteredItems.value.length / knowledgePageSize)))
const pagedItems = computed(() => {
  const start = (knowledgePage.value - 1) * knowledgePageSize
  return filteredItems.value.slice(start, start + knowledgePageSize)
})
const draftCount = computed(() => items.value.filter(item => item.state === 'draft').length)
const reviewCount = computed(() =>
  items.value.filter(item => ['submitted', 'review', 'checked'].includes(item.state)).length)
const publishedCount = computed(() => items.value.filter(item => item.state === 'published').length)
const withdrawnCount = computed(() => items.value.filter(item => ['rejected', 'rolled_back'].includes(item.state)).length)
const metricRows = computed(() => Object.entries(metrics.value?.by_status ?? {}))
const maxMetric = computed(() => Math.max(1, ...metricRows.value.map(([, count]) => count)))
function setTab(value: string) {
  tab.value = value
  const query = value === 'metrics' ? { view: 'analytics' } : value === 'sops' ? { view: 'sops' } : value === 'products' ? { view: 'products' } : {}
  void router.replace({ path: '/operations', query })
}
watch(() => route.query.view, value => {
  tab.value = value === 'analytics' ? 'metrics' : value === 'sops' ? 'sops' : value === 'products' ? 'products' : 'knowledge'
})
async function load() {
  error.value = ''
  try {
    metrics.value = await api<Metrics>(`/staff/metrics?days=${metricRange.value}`)
    items.value = await api<Knowledge[]>('/staff/knowledge')
    sources.value = (await api<{ documents: Document[] }>('/resources')).documents
    sops.value = await api('/staff/sops')
    rulePackages.value = await api('/staff/rule-packages')
    // 加载真实产品目录，供 SOP / 规则包产品下拉使用
    const catalog: ProductSummary[] = []
    for (let offset = 0; ; offset += 100) {
      const page = await api<{ products: ProductSummary[]; total: number }>(
        `/products?offset=${offset}&limit=100`)
      catalog.push(...page.products)
      if (catalog.length >= page.total || !page.products.length) break
    }
    products.value = catalog
    if (selected.value) selected.value = items.value.find(k => k.id === selected.value!.id)
  } catch (e) { error.value = (e as Error).message }
}
onMounted(load)
watch([knowledgeFilter, knowledgeProduct, knowledgeQuery], () => { knowledgePage.value = 1 })
async function setMetricRange(days: number) {
  metricRange.value = days
  metrics.value = await api<Metrics>(`/staff/metrics?days=${days}`)
}
function exportMetrics() {
  if (!metrics.value) return
  const rows = [
    ['指标', '值'],
    ['统计范围', metrics.value.scope],
    ['累计服务', metrics.value.services],
    ['沟通消息', metrics.value.messages],
    ['已发布知识', metrics.value.knowledge_published],
    ['有效评价', metrics.value.ratings_count],
    ['服务评分', metrics.value.rating_average ?? ''],
    ['门控放行率', metrics.value.gates?.allow_rate ?? ''],
    ['工具调用', metrics.value.tools?.total ?? 0],
  ]
  const csv = rows.map(row => row.map(value => `"${String(value).replaceAll('"', '""')}"`).join(',')).join('\n')
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([`\uFEFF${csv}`], { type: 'text/csv;charset=utf-8' }))
  link.download = `traceweave-metrics-${metricRange.value}d.csv`
  link.click()
  URL.revokeObjectURL(link.href)
}
async function create() {
  busy.value = true; error.value = ''
  try {
    const created = await api<Knowledge>('/staff/knowledge', 'POST', form.value)
    creating.value = false; form.value = { title: '', answer: '', conditions: '', source_ids: [] }
    await load()
    selected.value = items.value.find(item => item.id === created.id) ?? created
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
async function action(action: string) {
  if (!selected.value || reason.value.trim().length < 2) { error.value = '请填写至少两个字的处理依据'; return }
  busy.value = true; error.value = ''
  try {
    selected.value = await api<Knowledge>(`/staff/knowledge/${selected.value.id}`, 'POST', {
      action, expected_version: selected.value.version, reason: reason.value,
      rights_confirmed: action === 'submit' && rightsConfirmed.value,
      redaction_confirmed: action === 'submit' && redactionConfirmed.value,
    })
    reason.value = ''
    rightsConfirmed.value = false
    redactionConfirmed.value = false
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
      source_ids: [sopForm.value.source_id],
      countries: sopForm.value.countries.split(',').map(value => value.trim()).filter(Boolean),
      channels: sopForm.value.channels.split(',').map(value => value.trim()).filter(Boolean),
      effective_from: isoDate(sopForm.value.effective_from),
      effective_to: isoDate(sopForm.value.effective_to),
      steps: sopForm.value.steps.map((step, index) => ({
        instruction: step.instruction,
        expected_observation: step.expected_observation,
        stop_condition: step.stop_condition,
        source_id: sopForm.value.source_id,
        next_by_result: {
          not_resolved: step.next_not_resolved === 'next' && index + 1 < sopForm.value.steps.length
            ? index + 1
            : step.next_not_resolved === 'complete' ? 'complete' : 'handoff',
        },
      })),
    })
    sopForm.value.title = ''
    await load()
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
function moveStep(index: number, direction: -1 | 1) {
  const next = index + direction
  if (next < 0 || next >= sopForm.value.steps.length) return
  const steps = [...sopForm.value.steps]
  ;[steps[index], steps[next]] = [steps[next], steps[index]]
  sopForm.value.steps = steps
}
function removeStep(index: number) {
  if (sopForm.value.steps.length === 1) return
  sopForm.value.steps.splice(index, 1)
}
async function reviewSop(item: typeof sops.value[number], decision: 'approve' | 'reject') {
  busy.value = true; error.value = ''
  try {
    await api(`/staff/sops/${item.id}/review`, 'POST', {
      expected_version: item.version, decision,
      note: decision === 'approve' ? '已复核来源、步骤分支和安全停止条件' : '审核未通过，退回修订',
    })
    await load()
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
async function createRulePackage() {
  busy.value = true; error.value = ''
  try {
    await api('/staff/rule-packages', 'POST', {
      name: ruleForm.value.name, version: ruleForm.value.version,
      products: [ruleForm.value.product],
      countries: ruleForm.value.countries.split(',').map(value => value.trim()).filter(Boolean),
      channels: ruleForm.value.channels.split(',').map(value => value.trim()).filter(Boolean),
      effective_from: isoDate(ruleForm.value.effective_from),
      effective_to: isoDate(ruleForm.value.effective_to),
      rules: { [ruleForm.value.action]: {
        enabled: ruleForm.value.enabled,
        manual_review: ruleForm.value.manual_review,
        manual_review_reason: ruleForm.value.manual_review ? 'REQUIRES_HUMAN_REVIEW' : null,
        required_fields: ruleForm.value.required_fields.split(',').map(v => v.trim()).filter(Boolean),
        blocked_reason: ruleForm.value.reason,
      } },
    })
    ruleForm.value.name = ''; ruleForm.value.version = ''
    await load()
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
async function reviewRulePackage(item: typeof rulePackages.value[number],
  decision: 'approve' | 'reject') {
  busy.value = true; error.value = ''
  try {
    await api(`/staff/rule-packages/${item.id}/review`, 'POST', {
      expected_version: 1, decision,
      note: decision === 'approve' ? '已复核规则范围、原因码和生效条件' : '规则审核未通过',
    })
    await load()
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
</script>
<template>
  <div class="page operations-page" :class="`operations-${tab}`">
    <header class="operations-heading">
      <div><h1>{{ tab === 'metrics' ? '服务分析' : tab === 'sops' ? '排障流程管理' : tab === 'products' ? '产品档案' : '知识管理与数据分析' }}</h1><p>{{ tab === 'metrics' && metrics ? `${metrics.scope} · 数据来自已登记服务，缺失数据不参与计算。` : tab === 'sops' ? '只有经过来源核验和人工审核的流程，才会发给买家执行。' : tab === 'products' ? '工作人员只读产品档案；不会跳转到买家支持页面。' : '知识候选流程：显式提交 → 独立审核 → 离线评测 → 独立发布；未发布候选与线上索引隔离。' }}</p></div>
      <div class="operations-actions">
        <button v-if="tab === 'metrics'" class="button small" @click="exportMetrics"><Download :size="14" /> 导出</button>
        <button v-else-if="tab === 'knowledge'" class="button primary small" aria-label="新建" @click="creating = true; selected = undefined"><Plus :size="15" /> 新建知识候选</button>
        <button class="icon-button" aria-label="刷新" title="刷新" @click="load"><RefreshCw :size="16" /></button>
      </div>
    </header>
    <nav class="operations-tabs" aria-label="运营视图">
      <button :class="{ active: tab === 'knowledge' }" @click="setTab('knowledge')">知识维护</button>
      <button :class="{ active: tab === 'sops' }" @click="setTab('sops')">排障流程</button>
      <button :class="{ active: tab === 'metrics' }" @click="setTab('metrics')">服务分析</button>
      <button :class="{ active: tab === 'products' }" @click="setTab('products')">产品档案</button>
    </nav>
    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <template v-if="tab === 'products'">
      <section class="staff-product-archive">
        <header><div><h2>产品目录</h2><p>共 {{ products.length }} 个产品，仅展示工作人员核对所需的目录元数据。</p></div><label class="knowledge-search"><Search :size="14" /><span class="sr-only">搜索产品档案</span><input v-model="productQuery" placeholder="搜索型号、名称或分类"></label></header>
        <div class="staff-product-grid">
          <article v-for="product in filteredProducts" :key="product.product_id" class="staff-product-card">
            <div class="staff-product-image"><img v-if="product.image_url" :src="product.image_url" :alt="`${product.product_name} 产品图`" loading="lazy"><Package v-else :size="28" /></div>
            <div><span>{{ product.model_number || '暂无型号' }}</span><h3>{{ product.product_name }}</h3><p>{{ product.category_path.join(' / ') || '未分类' }}</p><small>文档 {{ product.support_counts.downloads ?? 0 }} · 文章 {{ product.support_counts.articles ?? 0 }} · 视频 {{ product.support_counts.videos ?? 0 }}</small></div>
          </article>
        </div>
        <div v-if="!filteredProducts.length" class="empty"><Package :size="28" /><p>没有匹配的产品档案。</p></div>
      </section>
    </template>

    <template v-else-if="tab === 'metrics' && metrics">
      <div class="analytics-controls"><div class="analytics-range"><button :class="{ active: metricRange === 7 }" @click="setMetricRange(7)">近 7 天</button><button :class="{ active: metricRange === 30 }" @click="setMetricRange(30)">近 30 天</button></div><span>{{ date(metrics.measured_at) }} 更新</span></div>
      <div class="metric-grid">
        <article><span>累计服务</span><strong>{{ metrics.services }}</strong><small>当前统计范围内的真实服务记录</small></article>
        <article><span>沟通消息</span><strong>{{ metrics.messages }}</strong><small>买家、助手与工作人员消息总量</small></article>
        <article><span>已发布知识</span><strong>{{ metrics.knowledge_published }}</strong><small>通过审核并处于发布状态</small></article>
        <article><span>服务评分</span><strong>{{ metrics.rating_average ?? '—' }}</strong><small>{{ metrics.ratings_count }} 份有效评价</small></article>
        <article><span>门控放行率</span><strong>{{ metrics.gates?.allow_rate == null ? '—' : `${Math.round(metrics.gates.allow_rate * 100)}%` }}</strong><small>{{ metrics.gates?.total ?? 0 }} 次风险门控决策</small></article>
        <article><span>工具执行</span><strong>{{ metrics.tools?.by_status.completed ?? 0 }}</strong><small>{{ metrics.tools?.total ?? 0 }} 次调用 · 平均 {{ metrics.tools?.average_duration_ms ?? 0 }} ms</small></article>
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
          <article v-for="item in sops" :key="item.id" class="knowledge-row"><div><h3>{{ item.title }}</h3><small>{{ item.product }} · v{{ item.version }}</small></div><span class="badge">{{ label(item.state) }}</span><div v-if="item.state === 'draft' && item.created_by !== portal.identity?.user_id" class="button-row"><button class="button small" :disabled="busy" @click="reviewSop(item, 'approve')">审核发布</button><button class="text-link" :disabled="busy" @click="reviewSop(item, 'reject')">驳回</button></div></article>
        </section>
        <form class="knowledge-editor sop-editor" @submit.prevent="publishSop">
          <h2>创建有来源的流程草稿</h2>
          <label>适用产品型号<select v-model="sopForm.product"><option v-if="!productOptions.length" value="T2080">T2080 · S1 Pro RoboVac</option><option v-for="item in productOptions" :key="item.pn" :value="item.pn">{{ item.title }}</option></select></label>
          <label>流程名称<input v-model="sopForm.title" required minlength="2" maxlength="160"></label>
          <label>适用故障关键词<input v-model="sopForm.symptom" required maxlength="100"></label>
          <label>核验的官方来源<select v-model="sopForm.source_id" required><option value="" disabled>选择有正文和 SHA 的来源</option><option v-for="item in sources.filter(s => s.indexed && s.sha256 && (!s.product_numbers.length || s.product_numbers.includes(sopForm.product)))" :key="item.id" :value="item.id">{{ item.title }}</option></select></label>
          <div class="governance-grid"><label>适用国家代码<input v-model="sopForm.countries" placeholder="CN, US；留空表示不限"></label><label>适用渠道<input v-model="sopForm.channels" placeholder="web；留空表示不限"></label><label>生效时间<input v-model="sopForm.effective_from" type="datetime-local" required></label><label>失效时间<input v-model="sopForm.effective_to" type="datetime-local"></label></div>
          <fieldset v-for="(step, index) in sopForm.steps" :key="index"><legend>步骤 {{ index + 1 }}</legend><div class="step-actions"><button type="button" class="icon-button" :disabled="index === 0" :aria-label="`上移步骤 ${index + 1}`" @click="moveStep(index, -1)"><ArrowUp :size="14" /></button><button type="button" class="icon-button" :disabled="index === sopForm.steps.length - 1" :aria-label="`下移步骤 ${index + 1}`" @click="moveStep(index, 1)"><ArrowDown :size="14" /></button><button type="button" class="icon-button danger" :disabled="sopForm.steps.length === 1" :aria-label="`删除步骤 ${index + 1}`" @click="removeStep(index)"><Trash2 :size="14" /></button></div><label>操作说明<textarea v-model="step.instruction" required minlength="5" maxlength="1500" rows="2" /></label><label>预期观察<input v-model="step.expected_observation" required minlength="2" maxlength="800"></label><label>停止条件<input v-model="step.stop_condition" required minlength="2" maxlength="800"></label><label>仍未恢复时<select v-model="step.next_not_resolved"><option value="next">进入下一步；若无下一步则转人工</option><option value="handoff">立即转人工</option><option value="complete">按分支结束流程</option></select></label></fieldset>
          <button v-if="sopForm.steps.length < 5" type="button" class="text-link" @click="sopForm.steps.push({ instruction: '', expected_observation: '', stop_condition: '', next_not_resolved: 'next' })">添加下一步骤</button>
          <p class="form-hint">提交后由另一名工作人员复核来源、分支和停止条件；创建人不能自行发布。</p>
          <button class="button primary" :disabled="busy">提交审核草稿</button>
        </form>
      </div>
      <div class="sop-layout">
        <section class="sop-list">
          <header><div><h2>版本化售后规则包</h2><p>按产品和动作管理，发布同样要求独立审核。</p></div><span>{{ rulePackages.length }} 个</span></header>
          <p v-if="!rulePackages.length" class="empty">尚未创建规则包，系统继续使用代码内保守规则。</p>
          <article v-for="item in rulePackages" :key="item.id" class="knowledge-row"><div><h3>{{ item.name }}</h3><small>{{ item.version }} · {{ item.sha256.slice(0, 12) }}</small></div><span class="badge">{{ label(item.state) }}</span><div v-if="item.state === 'draft' && item.created_by !== portal.identity?.user_id" class="button-row"><button class="button small" :disabled="busy" @click="reviewRulePackage(item, 'approve')">审核发布</button><button class="text-link" :disabled="busy" @click="reviewRulePackage(item, 'reject')">驳回</button></div></article>
        </section>
        <form class="knowledge-editor sop-editor" @submit.prevent="createRulePackage">
          <h2>创建规则包草稿</h2>
          <label>规则包名称<input v-model="ruleForm.name" required minlength="2" maxlength="100"></label>
          <label>版本<input v-model="ruleForm.version" required maxlength="40" placeholder="例如 2026.10.13"></label>
          <label>适用产品<select v-model="ruleForm.product"><option v-if="!productOptions.length" value="T2080">T2080 · S1 Pro RoboVac</option><option v-for="item in productOptions" :key="item.pn" :value="item.pn">{{ item.title }}</option></select></label>
          <label>办理动作<select v-model="ruleForm.action"><option value="replenishment">补发</option><option value="replacement">换货</option><option value="refund">退款</option></select></label>
          <label class="check-label"><input v-model="ruleForm.enabled" type="checkbox"> 允许该动作进入资格核验</label>
          <label class="check-label"><input v-model="ruleForm.manual_review" type="checkbox"> 命中后仍需人工复核</label>
          <label>额外必填字段<input v-model="ruleForm.required_fields" placeholder="用英文逗号分隔"></label>
          <label>禁用原因码<input v-model="ruleForm.reason" required pattern="[A-Z][A-Z0-9_]*"></label>
          <div class="governance-grid"><label>适用国家代码<input v-model="ruleForm.countries" placeholder="CN, US；留空表示不限"></label><label>适用渠道<input v-model="ruleForm.channels" placeholder="web；留空表示不限"></label><label>生效时间<input v-model="ruleForm.effective_from" type="datetime-local" required></label><label>失效时间<input v-model="ruleForm.effective_to" type="datetime-local"></label></div>
          <p class="form-hint">草稿不会立即生效，需由另一名工作人员审核发布。</p>
          <button class="button primary" :disabled="busy">提交规则草稿</button>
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
        <label class="product-filter"><span class="sr-only">知识产品筛选</span><select v-model="knowledgeProduct"><option value="all">全部产品</option><option v-for="[pn, count] in knowledgeProductOptions" :key="pn" :value="pn">{{ pn }}（{{ count }}）</option></select></label>
        <label class="knowledge-search"><Search :size="14" /><span class="sr-only">搜索知识标题或来源</span><input v-model="knowledgeQuery" placeholder="搜索知识标题或来源"></label>
      </div>
      <div class="knowledge-table-wrap" tabindex="0">
        <table class="knowledge-table">
          <thead><tr><th>知识标题</th><th>适用产品</th><th>来源</th><th>版本</th><th>状态</th><th>更新时间</th></tr></thead>
          <tbody>
            <tr v-for="item in pagedItems" :key="item.id" class="knowledge-row" :class="{ selected: selected?.id === item.id }" @click="selected = item; creating = false; reason = ''">
              <td><button class="knowledge-title-button"><strong>{{ item.title }}</strong><small>{{ item.conditions }}</small></button></td>
              <td><span v-if="knowledgeProducts(item).length">{{ knowledgeProducts(item).join('、') }}</span><span v-else class="quiet">通用</span></td><td>{{ item.source_ids.length }} 项来源</td><td>v{{ item.version }}</td><td><span class="badge" :class="item.state">{{ label(item.state) }}</span></td><td>{{ date(item.updated_at) }}</td>
            </tr>
          </tbody>
        </table>
        <div v-if="!filteredItems.length" class="empty"><BookOpen :size="28" /><p>当前筛选条件下没有知识条目。</p></div>
      </div>
      <div class="knowledge-pagination"><span>共 {{ filteredItems.length }} 条知识条目 · 每页 {{ knowledgePageSize }} 条</span><button class="icon-button" aria-label="上一页" :disabled="knowledgePage === 1" @click="knowledgePage--"><ChevronLeft :size="15" /></button><b>{{ knowledgePage }} / {{ knowledgePages }}</b><button class="icon-button" aria-label="下一页" :disabled="knowledgePage === knowledgePages" @click="knowledgePage++"><ChevronRight :size="15" /></button></div>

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
        <h3>引用来源</h3><template v-for="id in selected.source_ids" :key="id"><a v-if="sourceById(id)?.url" :href="sourceById(id)?.url || undefined" target="_blank" rel="noopener" class="source-link">{{ sourceById(id)?.title ?? id }}</a><span v-else class="source-link">{{ sourceById(id)?.title ?? id }} · 暂无外部链接</span></template>
        <div v-if="Object.keys(selected.checks).length" class="check-results"><h3>实际检查结果</h3><p>来源校验：{{ selected.checks.sources_verified ? '通过' : '未通过' }}</p><p>常见个人信息格式检查：{{ selected.checks.privacy_pattern_check ? '通过' : '未通过' }}</p><small>{{ selected.checks.method }}</small></div>
        <div v-if="selected.state === 'draft'" class="check-results"><label><input v-model="rightsConfirmed" type="checkbox"> 已确认内容使用许可与来源权利</label><label><input v-model="redactionConfirmed" type="checkbox"> 已复核脱敏结果</label></div>
        <form @submit.prevent><label>处理依据<textarea v-model="reason" rows="2" placeholder="记录人工核验结论或撤回原因" /></label><div class="button-row">
          <button v-if="selected.state === 'draft'" class="button primary small" :disabled="busy || !rightsConfirmed || !redactionConfirmed" @click="action('submit')">提交治理审核</button>
          <button v-if="selected.state === 'submitted' && selected.submitted_by !== portal.identity?.user_id" class="button primary small" :disabled="busy" @click="action('review')">独立审核</button>
          <button v-if="selected.state === 'review'" class="button primary small" :disabled="busy" @click="action('evaluate')">执行离线评测</button>
          <button v-if="selected.state === 'checked' && ![selected.created_by, selected.submitted_by, selected.reviewed_by].includes(portal.identity?.user_id ?? null)" class="button primary small" :disabled="busy" @click="action('publish')">发布到知识库</button>
          <button v-if="selected.state === 'published'" class="button small" :disabled="busy" @click="action('rollback')">撤回发布</button>
          <button v-if="['draft', 'submitted', 'review', 'checked'].includes(selected.state)" class="button small" :disabled="busy" @click="action('reject')">驳回</button>
        </div></form>
        <details><summary>变更记录</summary><ol class="timeline"><li v-for="(history, index) in selected.history" :key="index"><time>{{ date(history.at) }}</time><p>{{ history.action }} · {{ history.reason }}</p></li></ol></details>
        <div class="knowledge-workflow"><div><i /><span>草稿</span></div><div><i /><span>显式提交</span></div><div><i /><span>独立审核</span></div><div><i /><span>离线评测</span></div><div><i /><span>版本发布</span></div></div>
      </article>
    </template>
  </div>
</template>
