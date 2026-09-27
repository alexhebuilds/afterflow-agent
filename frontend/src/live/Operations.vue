<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { BookOpen, RefreshCw } from '@lucide/vue'
import { api } from './store'
import { date, label, type Document, type Knowledge, type Metrics } from './types'
const metrics = ref<Metrics>()
const items = ref<Knowledge[]>([])
const sources = ref<Document[]>([])
const error = ref('')
const busy = ref(false)
const tab = ref('knowledge')
const selected = ref<Knowledge>()
const reason = ref('')
const creating = ref(false)
const form = ref({ title: '', answer: '', conditions: '', source_ids: [] as string[] })
async function load() {
  error.value = ''
  try {
    metrics.value = await api<Metrics>('/staff/metrics')
    items.value = await api<Knowledge[]>('/staff/knowledge')
    sources.value = (await api<{ documents: Document[] }>('/resources')).documents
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
</script>
<template>
  <div class="page operations-page">
    <div class="section-heading"><div><div class="eyebrow">SELLER WORKSPACE</div><h1>知识与分析</h1><p class="quiet">把已核实的方法留下来，观察服务的实际处理情况。</p></div><button class="button small" @click="load"><RefreshCw :size="15" /> 刷新</button></div>
    <div class="tabs"><button :class="{ active: tab === 'knowledge' }" @click="tab = 'knowledge'">知识维护</button><button :class="{ active: tab === 'metrics' }" @click="tab = 'metrics'">服务分析</button></div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <template v-if="tab === 'metrics' && metrics">
      <p class="quiet">{{ metrics.scope }} · {{ date(metrics.measured_at) }} 更新</p>
      <div class="metric-grid"><article><span>累计服务</span><strong>{{ metrics.services }}</strong></article><article><span>沟通消息</span><strong>{{ metrics.messages }}</strong></article><article><span>已发布知识</span><strong>{{ metrics.knowledge_published }}</strong></article><article><span>服务评分 / {{ metrics.ratings_count }} 份评价</span><strong>{{ metrics.rating_average ?? '—' }}</strong></article></div>
      <section class="panel"><h2>服务进度分布</h2><p v-if="!metrics.services" class="empty">有服务记录后，这里将显示实际处理情况。</p><div v-for="(count, status) in metrics.by_status" :key="status" class="metric-bar"><span>{{ label(status) }}</span><progress :value="count" :max="metrics.services" :aria-label="label(status)" /><strong>{{ count }}</strong></div></section>
    </template>
    <div v-else class="knowledge-grid">
      <aside class="panel"><div class="section-heading"><h2>知识条目</h2><button class="button small" @click="creating = true; selected = undefined">新建</button></div><p v-if="!items.length" class="empty">尚未建立知识条目。<br>官方资料可在自助服务中直接查阅。</p><button v-for="k in items" :key="k.id" class="knowledge-row" :class="{ selected: selected?.id === k.id }" @click="selected = k; creating = false; reason = ''"><h3>{{ k.title }}</h3><span class="badge">{{ label(k.state) }}</span><small>v{{ k.version }}</small></button></aside>
      <form v-if="creating" class="panel knowledge-editor" @submit.prevent="create">
        <div class="eyebrow">NEW KNOWLEDGE</div><h2>整理一条可复用的解答</h2>
        <label>标题<input v-model="form.title" required minlength="2" maxlength="160"></label>
        <label>适用条件<textarea v-model="form.conditions" rows="2" required minlength="2" maxlength="2000" placeholder="型号、现象、前置条件与不适用情况" /></label>
        <label>解答与处理步骤<textarea v-model="form.answer" rows="8" required minlength="10" maxlength="12000" /></label>
        <label>参考来源<select v-model="form.source_ids" multiple required size="5"><option v-for="d in sources" :key="d.id" :value="d.id">{{ d.indexed ? '已存原文 · ' : '仅链接 · ' }}{{ d.title }}</option></select></label>
        <p class="form-hint">仅有链接的条目不能通过来源校验。发布前需人工核实准确性、适用范围和隐私。</p>
        <button class="button primary" :disabled="busy">保存草稿</button>
      </form>
      <article v-else-if="selected" class="panel knowledge-editor">
        <div class="section-heading"><span class="badge">{{ label(selected.state) }} · v{{ selected.version }}</span><button class="text-link" @click="revise">复制为修订草稿</button></div><h2>{{ selected.title }}</h2><h3>适用条件</h3><p class="preserve">{{ selected.conditions }}</p><h3>解答</h3><p class="preserve">{{ selected.answer }}</p>
        <h3>引用来源</h3><a v-for="id in selected.source_ids" :key="id" :href="sources.find(s => s.id === id)?.url" target="_blank" rel="noopener" class="source-link">{{ sources.find(s => s.id === id)?.title ?? id }}</a>
        <div v-if="Object.keys(selected.checks).length" class="check-results"><h3>实际检查结果</h3><p>来源校验：{{ selected.checks.sources_verified ? '通过' : '未通过' }}</p><p>常见个人信息格式检查：{{ selected.checks.privacy_pattern_check ? '通过' : '未通过' }}</p><small>{{ selected.checks.method }}</small></div>
        <form @submit.prevent><label>处理依据<textarea v-model="reason" rows="2" placeholder="记录人工核验结论或撤回原因" /></label><div class="button-row">
          <button v-if="selected.state === 'draft'" class="button primary small" :disabled="busy" @click="action('review')">确认人工审核</button>
          <button v-if="selected.state === 'review'" class="button primary small" :disabled="busy" @click="action('check')">执行来源与隐私检查</button>
          <button v-if="selected.state === 'checked'" class="button primary small" :disabled="busy" @click="action('publish')">发布到知识库</button>
          <button v-if="selected.state === 'published'" class="button small" :disabled="busy" @click="action('rollback')">撤回发布</button>
          <button v-if="['draft', 'review', 'checked'].includes(selected.state)" class="button small" :disabled="busy" @click="action('reject')">驳回</button>
        </div></form>
        <details><summary>变更记录</summary><ol class="timeline"><li v-for="(h, i) in selected.history" :key="i"><time>{{ date(h.at) }}</time><p>{{ h.action }} · {{ h.reason }}</p></li></ol></details>
      </article>
      <div v-else class="empty bordered"><BookOpen :size="35" :stroke-width="1.3" /><h2>让解决方法成为下一次帮助</h2><p>新建条目，或选择已有知识继续维护。</p></div>
    </div>
  </div>
</template>
