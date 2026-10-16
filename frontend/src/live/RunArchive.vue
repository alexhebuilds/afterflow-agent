<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import {
  ArrowLeft,
  CheckCircle2,
  Clipboard,
  FileClock,
  LockKeyhole,
  RefreshCw,
  ShieldCheck,
  Wrench,
} from '@lucide/vue'
import { api, usePortal } from './store'

interface RunArchive {
  service_ref: string
  service_title: string
  run_id: string
  mode: string
  read_only: boolean
  replay_contract: {
    schema_version: string; execution_allowed: boolean; source: string; snapshot_count: number
  }
  attempts: Record<string, unknown>[]
  nodes: {
    attempt_id: string; sequence: number; node: string; stage: string; status: string
    state_ref: Record<string, any>; state_sha256: string | null; error_code: string | null
    started_at: string; finished_at: string | null
  }[]
  tool_runs: {
    id: string; tool_id: string; status: string; input_hash: string
    output_hash: string | null; error_code: string | null; attempts: number
    duration_ms: number | null
  }[]
  rule_runs: {
    id: string; rule_package_id: string | null; policy_version: string
    input_hash: string; output_hash: string
  }[]
  gate_decisions: {
    id: string; risk: string; score_bps: number; threshold_bps: number
    decision: string; reason_codes: string[]; calibration_version: string
  }[]
  audit_chain: { events: number; head: string | null; verified: boolean }
}

const route = useRoute()
const portal = usePortal()
const archive = ref<RunArchive>()
const error = ref('')
const loading = ref(true)
const tab = ref<'timeline' | 'decisions' | 'tools'>('timeline')
const selectedNodeKey = ref('')
const runId = computed(() => String(route.params.run_id))
const selectedNode = computed(() => archive.value?.nodes.find(node =>
  `${node.attempt_id}-${node.sequence}` === selectedNodeKey.value,
))
const shortHash = (value?: string | null) => value ? `${value.slice(0, 12)}…${value.slice(-8)}` : '—'
const formatTime = (value?: string | null) => value
  ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'medium' }).format(new Date(value))
  : '未完成'

async function load() {
  loading.value = true
  error.value = ''
  try {
    archive.value = await api<RunArchive>(`/staff/runs/${runId.value}/archive`)
    const latest = archive.value.nodes.at(-1)
    selectedNodeKey.value = latest ? `${latest.attempt_id}-${latest.sequence}` : ''
  }
  catch (e) { error.value = (e as Error).message }
  finally { loading.value = false }
}
async function copyHash(value?: string | null) {
  if (!value) return
  // HTTP deployments do not expose navigator.clipboard, so retain a selection fallback.
  if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(value)
  else {
    const area = document.createElement('textarea')
    area.value = value
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.append(area)
    area.select()
    document.execCommand('copy')
    area.remove()
  }
  portal.notify('SHA-256 已复制')
}
onMounted(load)
</script>

<template>
  <div class="page run-archive-page">
    <header class="archive-heading">
      <RouterLink :to="archive ? { path: '/agent', query: { service: archive.service_ref } } : '/agent'" class="text-link"><ArrowLeft :size="16" />返回服务处理</RouterLink>
      <div class="archive-title">
        <div><div class="eyebrow">RECORDED REPLAY</div><h1>{{ archive?.service_title || '运行归档' }}</h1><p>{{ runId }}</p></div>
        <button class="icon-button" aria-label="刷新运行归档" title="刷新" @click="load"><RefreshCw :size="16" /></button>
      </div>
    </header>

    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-else-if="loading" class="empty" role="status">正在读取脱敏运行归档…</p>
    <template v-else-if="archive">
      <section class="archive-integrity" :class="{ verified: archive.audit_chain.verified }">
        <ShieldCheck :size="22" />
        <div><strong>{{ archive.audit_chain.verified ? '审计链校验通过' : '审计链校验未通过' }}</strong><p>这是只读历史记录，不会重新调用模型、工具或业务接口。</p></div>
        <span>{{ archive.audit_chain.events }} 条审计事件</span>
      </section>

      <div class="archive-summary">
        <article><FileClock :size="18" /><span>运行模式</span><strong>{{ archive.mode }}</strong></article>
        <article><LockKeyhole :size="18" /><span>访问属性</span><strong>{{ archive.read_only ? '只读' : '可变更' }}</strong></article>
        <article><CheckCircle2 :size="18" /><span>节点执行</span><strong>{{ archive.nodes.length }}</strong></article>
        <article><Wrench :size="18" /><span>工具调用</span><strong>{{ archive.tool_runs.length }}</strong></article>
      </div>

      <nav class="operations-tabs archive-tabs" aria-label="归档视图">
        <button :class="{ active: tab === 'timeline' }" @click="tab = 'timeline'">阶段回放</button>
        <button :class="{ active: tab === 'decisions' }" @click="tab = 'decisions'">规则与门控</button>
        <button :class="{ active: tab === 'tools' }" @click="tab = 'tools'">工具与版本</button>
      </nav>

      <section v-if="tab === 'timeline'" class="archive-panel">
        <header><div><h2>公共阶段时间线</h2><p>选择节点查看当时写入的脱敏状态快照；回放不会重新执行。</p></div><span>{{ archive.replay_contract.snapshot_count }} 个快照</span></header>
        <div v-if="archive.nodes.length" class="archive-replay-layout">
          <ol class="archive-timeline">
            <li v-for="node in archive.nodes" :key="`${node.attempt_id}-${node.sequence}`" :class="{ selected: selectedNodeKey === `${node.attempt_id}-${node.sequence}` }">
              <i :class="node.status" />
              <button class="archive-node-main" @click="selectedNodeKey = `${node.attempt_id}-${node.sequence}`"><span>{{ node.stage }}</span><h3>{{ node.node }}</h3><p>{{ formatTime(node.started_at) }} → {{ formatTime(node.finished_at) }}</p><small v-if="node.error_code">错误码：{{ node.error_code }}</small></button>
              <button v-if="node.state_sha256" class="hash-button" title="复制状态 SHA-256" @click.stop="copyHash(node.state_sha256)"><Clipboard :size="13" />{{ shortHash(node.state_sha256) }}</button>
            </li>
          </ol>
          <aside v-if="selectedNode" class="archive-snapshot" aria-live="polite">
            <header><div><span>RECORDED STATE</span><h3>{{ selectedNode.node }}</h3></div><span :class="{ verified: selectedNode.state_ref.snapshot_verified }">{{ selectedNode.state_ref.snapshot_verified ? '哈希一致' : '旧版摘要' }}</span></header>
            <dl>
              <div><dt>状态 Schema</dt><dd>{{ selectedNode.state_ref.schema_version || 'legacy' }}</dd></div>
              <div><dt>证据版本</dt><dd>{{ selectedNode.state_ref.input_version ?? '—' }}</dd></div>
              <div><dt>产品绑定</dt><dd>{{ selectedNode.state_ref.normalized_request?.pn || '未确认' }}<small v-if="selectedNode.state_ref.normalized_request?.product_id">{{ selectedNode.state_ref.normalized_request.product_id }}</small></dd></div>
              <div><dt>意图数量</dt><dd>{{ selectedNode.state_ref.normalized_request?.intent_count ?? 0 }}</dd></div>
              <div><dt>对话行为</dt><dd>{{ selectedNode.state_ref.understanding?.dialogue_act || '—' }}</dd></div>
              <div><dt>下一动作</dt><dd>{{ selectedNode.state_ref.response?.next_action || '—' }}</dd></div>
            </dl>
            <div class="archive-snapshot-hashes"><span>规范输入<button class="hash-button" @click="copyHash(selectedNode.state_ref.normalized_request?.input_hash)"><Clipboard :size="13" />{{ shortHash(selectedNode.state_ref.normalized_request?.input_hash) }}</button></span><span>状态快照<button class="hash-button" @click="copyHash(selectedNode.state_ref.graph_state_sha256)"><Clipboard :size="13" />{{ shortHash(selectedNode.state_ref.graph_state_sha256) }}</button></span></div>
            <div v-if="selectedNode.state_ref.understanding?.intents?.length" class="archive-intents"><span v-for="intent in selectedNode.state_ref.understanding.intents" :key="`${intent.intent}-${intent.action}`">{{ intent.intent }}<small v-if="intent.action && intent.action !== 'none'"> · {{ intent.action }}</small></span></div>
          </aside>
        </div>
        <p v-else class="empty">本次运行没有可回放的节点记录。</p>
      </section>

      <section v-else-if="tab === 'decisions'" class="archive-grid">
        <article class="archive-panel"><header><h2>风险门控</h2><span>{{ archive.gate_decisions.length }} 条</span></header><div v-for="gate in archive.gate_decisions" :key="gate.id" class="archive-row"><div><strong>{{ gate.risk }} · {{ gate.decision }}</strong><p>{{ gate.reason_codes.join('、') || '无原因码' }}</p></div><span>{{ (gate.score_bps / 100).toFixed(0) }} / {{ (gate.threshold_bps / 100).toFixed(0) }}%</span></div><p v-if="!archive.gate_decisions.length" class="empty">没有门控记录。</p></article>
        <article class="archive-panel"><header><h2>规则运行</h2><span>{{ archive.rule_runs.length }} 条</span></header><div v-for="rule in archive.rule_runs" :key="rule.id" class="archive-row"><div><strong>{{ rule.policy_version }}</strong><p>{{ rule.rule_package_id || '内置保守规则' }}</p></div><button class="hash-button" title="复制输出 SHA-256" @click="copyHash(rule.output_hash)"><Clipboard :size="13" />{{ shortHash(rule.output_hash) }}</button></div><p v-if="!archive.rule_runs.length" class="empty">没有规则运行记录。</p></article>
      </section>

      <section v-else class="archive-grid">
        <article class="archive-panel"><header><h2>工具调用</h2><span>{{ archive.tool_runs.length }} 条</span></header><div v-for="tool in archive.tool_runs" :key="tool.id" class="archive-row"><div><strong>{{ tool.tool_id }}</strong><p>{{ tool.status }} · {{ tool.duration_ms ?? 0 }} ms · 尝试 {{ tool.attempts }} 次</p></div><button class="hash-button" title="复制输入 SHA-256" @click="copyHash(tool.input_hash)"><Clipboard :size="13" />{{ shortHash(tool.input_hash) }}</button></div><p v-if="!archive.tool_runs.length" class="empty">没有工具调用记录。</p></article>
        <article class="archive-panel"><header><h2>版本 Manifest</h2><span>{{ archive.attempts.length }} 份</span></header><pre v-for="(attempt, index) in archive.attempts" :key="index">{{ JSON.stringify(attempt, null, 2) }}</pre><p v-if="!archive.attempts.length" class="empty">没有版本 Manifest。</p></article>
      </section>

      <section class="archive-chain">
        <span>审计链头</span><button class="hash-button" title="复制审计链 SHA-256" @click="copyHash(archive.audit_chain.head)"><Clipboard :size="13" />{{ shortHash(archive.audit_chain.head) }}</button>
      </section>
    </template>
  </div>
</template>
