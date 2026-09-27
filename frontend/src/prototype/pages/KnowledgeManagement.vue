<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArchiveRestore, Check, CirclePlus, FileCheck2, RotateCcw, Search, X } from '@lucide/vue'
import StatusBadge from '../components/StatusBadge.vue'
import { usePrototypeStore } from '../store'

const store = usePrototypeStore()
const query = ref('')
const status = ref('all')
const selectedId = ref(store.knowledge[0]?.candidate_id ?? '')
const createOpen = ref(false)
const title = ref('')
const scope = ref('S1 Pro T2080')
const source = ref('')
const filtered = computed(() => store.knowledge.filter(item => {
  const matchesStatus = status.value === 'all' || item.status === status.value
  const keyword = query.value.trim().toLowerCase()
  return matchesStatus && (!keyword || [item.title, item.scope, item.source].some(value => value.toLowerCase().includes(keyword)))
}))
const selected = computed(() => store.knowledge.find(item => item.candidate_id === selectedId.value) ?? filtered.value[0])

function addCandidate() {
  if (!title.value.trim() || !source.value.trim()) return
  store.addKnowledge(title.value, scope.value, source.value)
  selectedId.value = store.knowledge[0].candidate_id
  title.value = ''
  source.value = ''
  createOpen.value = false
}
</script>

<template>
  <div class="pt-admin-page">
    <header class="pt-admin-heading">
      <div><p class="pt-kicker">KNOWLEDGE GOVERNANCE</p><h1>知识管理</h1><p>候选、审核、发布与回滚均保留来源和版本。</p></div>
      <button class="pt-button primary" @click="createOpen = true"><CirclePlus :size="17" /> 新建候选</button>
    </header>

    <div class="pt-admin-layout">
      <aside class="pt-admin-list">
        <div class="pt-admin-filters">
          <label class="pt-search-field compact"><Search :size="16" /><span class="pt-sr-only">搜索知识</span><input v-model="query" placeholder="搜索标题或范围"></label>
          <select v-model="status" aria-label="知识状态">
            <option value="all">全部状态</option><option value="draft">草稿</option><option value="review">待审核</option><option value="published">已发布</option><option value="rejected">已驳回</option><option value="archived">已归档</option>
          </select>
        </div>
        <button v-for="item in filtered" :key="item.candidate_id" :class="{ active: selected?.candidate_id === item.candidate_id }" @click="selectedId = item.candidate_id">
          <div><strong>{{ item.title }}</strong><StatusBadge :status="item.status" /></div>
          <p>{{ item.scope }}</p>
          <small>v{{ item.version }} · {{ item.updated_at }}</small>
        </button>
      </aside>

      <main v-if="selected" class="pt-knowledge-editor">
        <header>
          <div><p class="pt-kicker">{{ selected.candidate_id }} · VERSION {{ selected.version }}</p><h2>{{ selected.title }}</h2></div>
          <StatusBadge :status="selected.status" />
        </header>
        <section class="pt-knowledge-source">
          <FileCheck2 :size="22" />
          <div><strong>来源可追溯</strong><p>{{ selected.source }}</p></div>
        </section>
        <dl>
          <div><dt>适用范围</dt><dd>{{ selected.scope }}</dd></div>
          <div><dt>质量检查</dt><dd>来源完整 · 产品型号明确 · 未包含个人服务内容</dd></div>
          <div><dt>发布影响</dt><dd>仅改变原型知识状态；不会同步真实检索索引。</dd></div>
        </dl>
        <section class="pt-knowledge-preview">
          <p class="pt-kicker">CONTENT PREVIEW</p>
          <h3>处理原则与建议步骤</h3>
          <p>先确认适用型号、问题发生阶段和必要安全前提，再按来源文档给出可验证步骤。无法从证据确认的内容不得写成确定结论。</p>
          <ol><li>核对产品与版本范围。</li><li>执行前说明风险和停止条件。</li><li>记录执行结果，未解决时进入下一步或转人工。</li></ol>
        </section>
        <footer>
          <button v-if="selected.status === 'draft'" class="pt-button secondary" @click="store.setKnowledgeStatus(selected.candidate_id, 'review')">提交审核</button>
          <button v-if="selected.status === 'review'" class="pt-button primary" @click="store.setKnowledgeStatus(selected.candidate_id, 'published')"><Check :size="16" /> 发布</button>
          <button v-if="selected.status === 'review'" class="pt-button secondary" @click="store.setKnowledgeStatus(selected.candidate_id, 'rejected')"><X :size="16" /> 驳回</button>
          <button v-if="selected.status === 'published'" class="pt-button secondary" @click="store.setKnowledgeStatus(selected.candidate_id, 'archived')"><RotateCcw :size="16" /> 回滚并归档</button>
          <button v-if="selected.status === 'archived' || selected.status === 'rejected'" class="pt-button secondary" @click="store.setKnowledgeStatus(selected.candidate_id, 'draft')"><ArchiveRestore :size="16" /> 恢复为草稿</button>
        </footer>
      </main>
    </div>

    <Teleport to="body">
      <div v-if="createOpen" class="pt-modal-layer" @click.self="createOpen = false">
        <form class="pt-modal small" role="dialog" aria-modal="true" aria-labelledby="new-knowledge-title" @submit.prevent="addCandidate">
          <header><div><p class="pt-kicker">NEW CANDIDATE</p><h2 id="new-knowledge-title">新建知识候选</h2></div><button type="button" class="pt-icon-button" aria-label="关闭" @click="createOpen = false"><X :size="19" /></button></header>
          <label>标题<input v-model="title" required></label>
          <label>适用范围<input v-model="scope" required></label>
          <label>参考来源<textarea v-model="source" rows="3" placeholder="填写可追溯的手册、SOP 或公告" required /></label>
          <footer><button type="button" class="pt-button ghost" @click="createOpen = false">取消</button><button class="pt-button primary">保存草稿</button></footer>
        </form>
      </div>
    </Teleport>
  </div>
</template>
